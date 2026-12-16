"""
WHIMSICAL FOREST - Runtime Settings Module

Mutable, validated game settings that live on top of the immutable defaults in
``config.py``. The options menu edits a *draft* copy of these values and only
pushes them into the live game when the player presses Apply, which is why this
module keeps two dictionaries side by side:

    ``GameSettings.draft``  values being edited in the options menu
    ``GameSettings.live``   values the running game is actually using

Validation happens in :meth:`GameSettings.coerce`, so a corrupt
``settings.json`` or a stray dropdown value can never crash the game: bad
entries are logged and replaced by the default.

Persistence uses plain JSON in ``config.SETTINGS_FILE`` so the file is readable
and editable by hand (``logs`` style errors are logged, never raised).
"""
import copy
import json
import os
import random

import config
import logging_config

_logger = logging_config.get_logger("settings")

#: Every persisted key, in the order they are written to disk.
SETTING_KEYS = (
    'resolution_label', 'fullscreen', 'creature_count', 'difficulty',
    'spawn_rate', 'music_volume', 'sfx_volume', 'muted', 'key_bindings', 'seed',
)

#: Actions the options menu allows the player to re-bind.
BINDABLE_ACTIONS = tuple(config.BINDABLE_ACTIONS)


def clamp_float(value, minimum: float, maximum: float, default: float = 0.0) -> float:
    """
    Clamp *value* into ``[minimum, maximum]`` falling back to *default*.

    @param value: Candidate value of any type
    @param minimum: Lower bound of the range
    @param maximum: Upper bound of the range
    @param default: Value used when *value* is not a number
    @returns Bounded float
    """
    try:
        number = float(value)
    except (TypeError, ValueError):
        _logger.warning("Value %r is not numeric, using %s", value, default)
        return float(default)
    if number != number:  # NaN guard - NaN never compares equal to itself
        return float(default)
    return max(float(minimum), min(float(maximum), number))


def clamp_int(value, minimum: int, maximum: int, default: int = 0) -> int:
    """
    Clamp *value* into the integer range ``[minimum, maximum]``.

    @param value: Candidate value of any type
    @param minimum: Lower bound of the range
    @param maximum: Upper bound of the range
    @param default: Value used when *value* cannot be read as an int
    @returns Bounded integer
    """
    try:
        number = int(round(float(value)))
    except (TypeError, ValueError):
        _logger.warning("Value %r is not integral, using %s", value, default)
        return int(default)
    return max(int(minimum), min(int(maximum), number))


def quantize_volume(value, steps: int = None) -> float:
    """
    Snap a volume level onto the discrete slider grid used by the UI.

    @param value: Volume in the 0.0 - 1.0 range
    @param steps: Number of slider positions, defaults to config.VOLUME_STEPS
    @returns Volume rounded to the nearest slider step
    """
    total = max(1, int(steps or config.VOLUME_STEPS))
    level = clamp_float(value, config.MIN_VOLUME, config.MAX_VOLUME,
                        config.DEFAULT_MUSIC_VOLUME)
    return round(round(level * total) / float(total), 4)


def resolution_labels() -> list:
    """
    Labels offered by the resolution dropdown (windowed sizes plus fullscreen).

    @returns List of display strings, e.g. ``["800x600", ..., "Fullscreen"]``
    """
    return list(config.RESOLUTION_LABELS) + [config.FULLSCREEN_LABEL]


def parse_resolution(label: str, desktop_size=None) -> tuple:
    """
    Translate a dropdown label into a ``(width, height)`` pair.

    @param label: Label such as ``"1280x720"`` or :data:`config.FULLSCREEN_LABEL`
    @param desktop_size: ``(w, h)`` of the desktop, used to resolve fullscreen
    @returns ``(width, height)`` tuple, falling back to the config default
    """
    text = str(label or '').strip().lower()
    if text in ('fullscreen', 'full', 'full screen'):
        if desktop_size:
            return (int(desktop_size[0]), int(desktop_size[1]))
        return (config.SCREEN_WIDTH, config.SCREEN_HEIGHT)
    for width, height in config.AVAILABLE_RESOLUTIONS:
        if text == "%dx%d" % (width, height):
            return (width, height)
    chunks = text.replace('*', 'x').split('x')
    numbers = [int(chunk) for chunk in chunks if chunk.isdigit()]
    if len(numbers) == 2 and numbers[0] > 0 and numbers[1] > 0:
        return (numbers[0], numbers[1])
    _logger.warning("Unrecognised resolution %r, using default window", label)
    return (config.SCREEN_WIDTH, config.SCREEN_HEIGHT)


class GameSettings(object):
    """
    Live plus draft game settings with validation, defaults and JSON I/O.

    @ivar draft: Copy the options menu edits
    @ivar live: Copy the game is running with
    """

    def __init__(self, data: dict = None):
        """
        Build settings from :data:`config.DEFAULT_SETTINGS` overlaid by *data*.

        @param data: Optional persisted/initial values (invalid entries are
            logged and replaced by their default)
        """
        self.live = copy.deepcopy(dict(config.DEFAULT_SETTINGS))
        self.draft = copy.deepcopy(self.live)
        if data:
            self.update(self.live, data)
            self.draft = copy.deepcopy(self.live)

    # -- mapping helpers ----------------------------------------------------
    def __getitem__(self, key: str):
        """Read a *live* value with ``settings['music_volume']`` syntax."""
        return self.live[key]

    def __setitem__(self, key: str, value) -> None:
        """Validate and store a *live* value immediately."""
        self.set(key, value, draft=False)

    def __contains__(self, key) -> bool:
        """Membership test against the persisted key list."""
        return key in self.live

    def __len__(self) -> int:
        """Number of persisted settings."""
        return len(self.live)

    def __iter__(self):
        """Iterate the persisted keys in display order."""
        return iter(self.keys())

    def __repr__(self):
        """Debug representation showing resolution and creature count."""
        return "<GameSettings %s creatures=%d music=%.2f sfx=%.2f>" % (
            self.live.get('resolution_label'), self.live.get('creature_count'),
            self.live.get('music_volume'), self.live.get('sfx_volume'))

    def keys(self) -> list:
        """
        Persisted setting names, defaults first, extras appended.

        @returns Every setting name held by the live mapping
        """
        names = [key for key in SETTING_KEYS if key in self.live]
        names += [key for key in sorted(self.live) if key not in SETTING_KEYS]
        return names

    def get(self, key: str, default=None):
        """
        Read one live value.

        @param key: Setting name
        @param default: Returned when the key is unknown
        @returns Stored value or *default*
        """
        return self.live.get(key, default)

    def as_dict(self) -> dict:
        """
        Deep copy of the live settings, safe to hand to other subsystems.

        @returns Plain :class:`dict` of every persisted setting
        """
        return copy.deepcopy(self.live)

    def draft_dict(self) -> dict:
        """
        Deep copy of the draft settings the options menu is editing.

        @returns Plain :class:`dict` of every pending setting
        """
        return copy.deepcopy(self.draft)

    # -- validation ---------------------------------------------------------
    @staticmethod
    def coerce(key: str, value):
        """
        Validate and normalise one setting.

        @param key: Setting name from :data:`SETTING_KEYS`
        @param value: Candidate value
        @returns Normalised value
        @raises ValueError: When *key* is not a known setting name
        """
        if key == 'resolution_label':
            label = str(value).strip()
            options = resolution_labels()
            if label not in options:
                raise ValueError("Unknown resolution %r (expected one of %s)"
                                 % (value, ', '.join(options)))
            return label
        if key == 'fullscreen':
            return bool(value)
        if key == 'creature_count':
            return clamp_int(value, config.MIN_CREATURE_COUNT,
                             config.MAX_CREATURE_COUNT,
                             config.DEFAULT_CREATURE_COUNT)
        if key == 'difficulty':
            if value not in config.DIFFICULTIES:
                raise ValueError("Unknown difficulty %r" % (value,))
            return str(value)
        if key == 'spawn_rate':
            if value not in config.CREATURE_SPAWN_RATES:
                raise ValueError("Unknown spawn rate %r" % (value,))
            return str(value)
        if key in ('music_volume', 'sfx_volume'):
            return quantize_volume(value)
        if key == 'muted':
            return bool(value)
        if key == 'key_bindings':
            return GameSettings.merge_bindings({}, value)
        if key == 'seed':
            if value in (None, '', 'random'):
                return None
            return clamp_int(value, -2 ** 31, 2 ** 31 - 1, 0)
        if key in config.DEFAULT_SETTINGS:
            return copy.deepcopy(value)
        raise ValueError("Unknown setting: %s" % (key,))

    @staticmethod
    def merge_bindings(bindings: dict, updates: dict) -> dict:
        """
        Merge *updates* into *bindings*, keeping only the known action names.

        Two actions may never end up on the same key: the row the player just
        edited keeps its key and the action that stood in the way is handed the
        key that was just freed (falling back to its own default), so re-binding
        can never quietly strand an action - the pause action most of all, which
        would lock the player out of the options screen for good.

        @param bindings: Existing ``{action: key name}`` mapping
        @param updates: Changes to apply on top of *bindings*
        @returns New dictionary covering every :data:`BINDABLE_ACTIONS` action
            with no key used twice
        """
        base = {}
        for action in BINDABLE_ACTIONS:
            current = (bindings or {}).get(action)
            if not current:
                current = config.DEFAULT_KEY_BINDINGS.get(action, '')
            base[action] = str(current).strip()
        merged = dict(base)
        changed = set()
        for action, value in dict(updates or {}).items():
            if action not in BINDABLE_ACTIONS or not value:
                continue
            text = str(value).strip()
            if not text:
                continue
            merged[action] = text
            changed.add(action)
        return GameSettings._distinct_bindings(merged, base, changed)

    @staticmethod
    def _distinct_bindings(merged: dict, base: dict, changed) -> dict:
        """
        Give every action a key of its own, freshly edited rows winning ties.

        @param merged: Proposed ``{action: key name}`` mapping, may repeat keys
        @param base: Mapping as it was before the updates were applied
        @param changed: Action names the updates just moved
        @returns Conflict free mapping in :data:`BINDABLE_ACTIONS` order
        """
        order = dict((action, index)
                     for index, action in enumerate(BINDABLE_ACTIONS))
        ranked = sorted(merged, key=lambda action: (
            0 if action in changed else 1, order.get(action, len(order))))
        owner = {}
        resolved = {}
        for action in ranked:
            key = merged.get(action) or config.DEFAULT_KEY_BINDINGS.get(
                action, '')
            if key not in owner:
                owner[key] = action
                resolved[action] = key
                continue
            holder = owner[key]
            candidates = [base.get(holder),
                          config.DEFAULT_KEY_BINDINGS.get(action)]
            candidates += list(config.DEFAULT_KEY_BINDINGS.values())
            # Last resort: any letter of the alphabet nobody is using yet, so a
            # hand-edited bindings file can never leave an action keyless.
            candidates += [chr(code) for code in range(ord('a'), ord('z') + 1)]
            for candidate in candidates:
                if candidate and candidate not in owner:
                    _logger.info("Key %r was already bound to %s, so %s moves "
                                 "to %r", key, holder, action, candidate)
                    owner[candidate] = action
                    resolved[action] = candidate
                    break
            else:  # pragma: no cover - only with more actions than usable keys
                _logger.warning("No free key left for %s; it shares %r with %s",
                                action, key, holder)
                resolved[action] = key
        return dict((action, resolved.get(action, base.get(action, '')))
                    for action in BINDABLE_ACTIONS)

    def set(self, key: str, value, draft: bool = False) -> bool:
        """
        Validate and store one setting, logging (and ignoring) bad input.

        @param key: Setting name
        @param value: Candidate value
        @param draft: When True only the draft copy changes (options menu)
        @returns True when the value was accepted
        """
        try:
            normalised = self.coerce(key, value)
        except (ValueError, TypeError) as exc:
            _logger.warning("Rejected setting %s=%r (%s)", key, value, exc)
            return False
        target = self.draft if draft else self.live
        target[key] = normalised
        if key == 'resolution_label' and \
                normalised.lower() == config.FULLSCREEN_LABEL.lower():
            target['fullscreen'] = True
        if not draft and key in ('music_volume', 'sfx_volume', 'muted'):
            _logger.info("Audio setting %s = %s", key, normalised)
        return True

    def update(self, target: dict, data: dict) -> dict:
        """
        Validate every entry of *data* into *target*, skipping bad keys.

        @param target: Dictionary to write into (``live`` or ``draft``)
        @param data: Values to overlay
        @returns The mutated *target* dictionary
        """
        for key, value in dict(data or {}).items():
            try:
                target[key] = self.coerce(key, value)
            except (ValueError, TypeError) as exc:
                _logger.warning("Skipped invalid setting %s=%r (%s)",
                                key, value, exc)
        return target

    def edit(self, **changes) -> dict:
        """
        Write option-menu changes into the draft copy.

        @param changes: Setting name/value keyword pairs
        @returns The updated draft dictionary
        """
        return self.update(self.draft, changes)

    def stage(self) -> None:
        """Copy the live settings into the draft (call when opening options)."""
        self.draft = copy.deepcopy(self.live)

    def revert(self) -> dict:
        """
        Discard pending edits.

        @returns The restored draft dictionary
        """
        self.draft = copy.deepcopy(self.live)
        return self.draft_dict()

    def commit(self, data: dict = None) -> dict:
        """
        Promote validated *data* (defaulting to the draft) into the live copy.

        @param data: Optional explicit values to commit
        @returns The new live dictionary
        """
        source = self.draft if data is None else data
        self.update(self.live, source)
        self.draft = copy.deepcopy(self.live)
        _logger.info("Settings applied: %r", self)
        return self.as_dict()

    def changed(self) -> list:
        """
        List the settings whose draft value differs from the live value.

        @returns Sorted list of changed setting names
        """
        return [key for key in self.keys()
                if self.draft.get(key) != self.live.get(key)]

    # -- convenience accessors ----------------------------------------------
    @property
    def resolution_label(self) -> str:
        """Resolution dropdown label currently in force."""
        return self.live.get('resolution_label', config.RESOLUTION_LABELS[0])

    @property
    def fullscreen(self) -> bool:
        """True when the window should cover the whole desktop."""
        return bool(self.live.get('fullscreen'))

    @property
    def creature_count(self) -> int:
        """Number of creatures a run hides in the forest."""
        return int(self.live.get('creature_count', config.DEFAULT_CREATURE_COUNT))

    @property
    def music_volume(self) -> float:
        """Music playback level in the 0.0 - 1.0 range."""
        return float(self.live.get('music_volume', config.DEFAULT_MUSIC_VOLUME))

    @property
    def sfx_volume(self) -> float:
        """Sound effect playback level in the 0.0 - 1.0 range."""
        return float(self.live.get('sfx_volume', config.DEFAULT_SFX_VOLUME))

    @property
    def key_bindings(self) -> dict:
        """Copy of the live ``{action: key name}`` binding map."""
        return copy.deepcopy(self.live.get('key_bindings',
                                           config.DEFAULT_KEY_BINDINGS))

    @property
    def move_interval(self) -> int:
        """Frames a creature wanders before re-rolling its heading."""
        return int(config.MOVE_INTERVAL_BY_DIFFICULTY.get(
            self.live.get('difficulty'), config.MOVE_INTERVAL))

    def screen_size(self, desktop_size=None) -> tuple:
        """
        Resolve the window size for the current resolution setting.

        @param desktop_size: Desktop dimensions used to satisfy fullscreen
        @returns ``(width, height)`` tuple in pixels
        """
        label = config.FULLSCREEN_LABEL if self.fullscreen \
            else self.resolution_label
        return parse_resolution(label, desktop_size)

    def resolve_seed(self, seed: int = None) -> int:
        """
        Pick the world seed for a run, honouring a fixed seed if configured.

        @param seed: Caller supplied override (the "replay this forest" case)
        @returns Integer seed usable by :class:`random.Random`
        """
        configured = self.live.get('seed')
        chosen = seed if seed is not None else configured
        if chosen is None:
            chosen = _system_random().randrange(1, 2 ** 31)
        return clamp_int(chosen, -2 ** 31, 2 ** 31 - 1, 1)

    # -- persistence ---------------------------------------------------------
    @property
    def path(self) -> str:
        """Absolute path of the JSON file backing these settings."""
        return config.asset_path(config.SETTINGS_FILE)

    def load(self, path: str = None) -> bool:
        """
        Merge the JSON settings file into the live and draft copies.

        A missing file is not an error - the game simply boots on defaults.

        @param path: Override of :data:`config.SETTINGS_FILE`
        @returns True when a file was read successfully
        """
        file_path = path or self.path
        if not os.path.isfile(file_path):
            _logger.info("No settings file at %s, using defaults", file_path)
            return False
        try:
            with open(file_path, 'r', encoding='utf-8') as handle:
                data = json.load(handle)
        except (OSError, ValueError) as exc:
            _logger.error("Could not read settings file %s (%s), using defaults",
                          file_path, exc)
            return False
        if not isinstance(data, dict):
            _logger.error("Settings file %s is not a JSON object, ignoring",
                          file_path)
            return False
        self.update(self.live, data)
        self.draft = copy.deepcopy(self.live)
        _logger.info("Loaded settings from %s", file_path)
        return True

    def save(self, path: str = None) -> bool:
        """
        Write the live settings to disk atomically.

        @param path: Override of :data:`config.SETTINGS_FILE`
        @returns True when the file was written
        """
        file_path = path or self.path
        config.ensure_directory(os.path.dirname(file_path))
        temp_path = file_path + '.tmp'
        payload = {key: self.live.get(key) for key in self.keys()}
        try:
            with open(temp_path, 'w', encoding='utf-8') as handle:
                json.dump(payload, handle, indent=2, sort_keys=False)
            os.replace(temp_path, file_path)
        except (OSError, TypeError, ValueError) as exc:
            _logger.error("Could not write settings file %s (%s)", file_path, exc)
            try:
                if os.path.exists(temp_path):
                    os.remove(temp_path)
            except OSError:  # pragma: no cover - cleanup is best effort
                _logger.debug("Temporary settings file %s left behind", temp_path)
            return False
        _logger.info("Saved settings to %s", file_path)
        return True


def _system_random():
    """
    Return a cryptographically strong RNG used to pick fresh world seeds.

    @returns :class:`random.Random` instance backed by OS entropy
    """
    return random.SystemRandom()


def load_settings(path: str = None) -> GameSettings:
    """
    Convenience constructor returning settings loaded from disk when present.

    @param path: Override of :data:`config.SETTINGS_FILE`
    @returns Fully populated :class:`GameSettings`
    """
    settings = GameSettings()
    settings.load(path)
    return settings
