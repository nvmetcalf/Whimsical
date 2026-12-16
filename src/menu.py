"""
WHIMSICAL FOREST - Menu System

The screens that sit on top of the forest: the main menu, the options screen,
and the small button / dropdown / slider / stepper / toggle widgets both of
them are built from.

Everything is painted through :mod:`sprites`, which renders procedural pixel
art (rounded panels, gold-rimmed plates, sliders, dropdown chevrons), so the
menu keeps working on a checkout that has no image assets at all.

Design rules honoured here:

* hovering a control highlights it in ``config.COLORS['gold']`` and plays
  ``sfx_button_hover.wav`` exactly once per entry,
* activating a control plays ``sfx_button_click.wav``,
* the options screen edits a *draft* copy of the settings; "Apply and Save"
  commits them, "Back" throws the edits away.

The documented contract surface is preserved: ``Dropdown(x, y, options)`` with
``update``/``draw``/``handle_click``, ``MenuSystem`` with
``update``/``draw``/``handle_input``/``get_selected_option`` and
``OptionsMenu(current_settings)`` with ``update_setting``/``apply_settings`` -
every extra keyword is optional, so older call sites keep working.
"""
import pygame

import config
import input_manager
import logging_config
import settings as settings_module
import sprites

_logger = logging_config.get_logger("menu")

# -- widget visual states (understood by sprites._button_theme) ---------------
STATE_NORMAL = "normal"
STATE_HOVER = "hover"
STATE_PRESSED = "pressed"
STATE_DISABLED = "disabled"
STATE_SELECTED = "selected"

#: Sound names the host application wires up through the ``on_sound`` callback.
SOUND_HOVER = "hover"
SOUND_CLICK = "click"

#: Actions the screens return from ``handle_input``.
ACTION_NONE = ""
ACTION_START = "start"
ACTION_OPTIONS = "options"
ACTION_EXIT = "exit"
ACTION_BACK = "back"
ACTION_APPLY = "apply"
ACTION_CONTINUE = "continue"
ACTION_RESTART = "restart"
ACTION_MENU = "menu"
#: Close the victory card and hand control back to the hero, who still has to
#: walk to the vessel before anything can leave.  There is no "set sail" action:
#: an island is left by going and standing next to the boat, not by a button.
ACTION_RETURN = "return"
ACTION_REBIND = "rebind"

#: Prefix of the option widget keys that edit ``key_bindings``.
KEY_ROW_PREFIX = "key:"

#: Screen size assumed before the first draw reports the real one.
FALLBACK_SIZE = (config.SCREEN_WIDTH, config.SCREEN_HEIGHT)


def notify_sound(callback, name: str) -> bool:
    """
    Fire an optional sound callback without ever letting audio break the UI.

    @param callback: Callable taking the effect name, or None
    @param name: Effect name such as ``"hover"``
    @returns True when the callback ran
    """
    if callback is None or not name:
        return False
    try:
        callback(name)
    except Exception as exc:  # pragma: no cover - audio must never crash a menu
        _logger.debug("Sound %s could not be played (%s)", name, exc)
        return False
    return True


def widget_state(rect, mouse_pos=None, pressed: bool = False,
                 enabled: bool = True) -> str:
    """
    Work out which visual state a control should be drawn in.

    @param rect: pygame.Rect of the control in screen coordinates
    @param mouse_pos: ``(x, y)`` pointer position, or None
    @param pressed: True while the primary mouse button is held down
    @param enabled: Disabled controls never highlight
    @returns One of the ``STATE_*`` names
    """
    if not enabled:
        return STATE_DISABLED
    if mouse_pos and rect.collidepoint(mouse_pos):
        return STATE_PRESSED if pressed else STATE_HOVER
    return STATE_NORMAL


class Button(object):
    """
    A clickable caption painted by the sprite factory matching its ``kind``.

    @ivar rect: Screen-space hit box
    @ivar action: String handed back to the host when the button is activated
    """

    #: Style name -> ``(sprite factory, default size, default caption size)``.
    STYLES = {
        "menu": (sprites.create_menu_button, config.BUTTON_SIZE, 26),
        "option": (sprites.create_option_button, config.OPTION_BUTTON_SIZE, 20),
        "small": (sprites.create_option_button, (56, 36), 20),
    }

    def __init__(self, action: str, label: str, rect=None, size=None,
                 kind: str = "menu", font_size: int = None,
                 enabled: bool = True, value: str = ""):
        """
        Create a button; its position is set later through :meth:`place`.

        @param action: Action string returned when the button is activated
        @param label: Caption drawn on the plate
        @param rect: Optional pygame.Rect (or 4-tuple) to start at
        @param size: ``(w, h)`` override, defaults to the style's size
        @param kind: ``"menu"``, ``"option"`` or ``"small"``
        @param font_size: Caption height, defaults to the style's height
        @param enabled: Disabled buttons cannot be hovered or clicked
        @param value: Secondary text shown by the ``option`` style
        """
        kind = kind if kind in self.STYLES else "menu"
        factory, style_size, style_font = self.STYLES[kind]
        self.kind = kind
        self.factory = factory
        self.action = str(action)
        self.label = "" if label is None else str(label)
        self.value = "" if value is None else str(value)
        self.font_size = int(font_size or style_font)
        rect_tuple = tuple(rect) if rect is not None else None
        if size:
            self.size = (int(size[0]), int(size[1]))
        elif rect_tuple is not None and len(rect_tuple) == 4:
            self.size = (int(rect_tuple[2]), int(rect_tuple[3]))
        else:
            self.size = tuple(style_size)
        self.rect = (pygame.Rect(rect_tuple) if rect_tuple
                     else pygame.Rect(0, 0, self.size[0], self.size[1]))
        self.enabled = bool(enabled)
        self.focused = False

    # -- geometry -------------------------------------------------------------
    def place(self, x: int, y: int, size=None) -> pygame.Rect:
        """
        Move (and optionally resize) the button, returning its rect.

        @param x: Left edge in screen pixels
        @param y: Top edge in screen pixels
        @param size: Optional ``(w, h)`` to resize to
        @returns The updated rect
        """
        if size:
            self.size = (int(size[0]), int(size[1]))
            self.rect.size = self.size
        self.rect.topleft = (int(x), int(y))
        return self.rect

    def contains(self, pos) -> bool:
        """
        Report whether *pos* lands on this button.

        @param pos: ``(x, y)`` screen coordinate
        @returns True when the point is inside the hit box
        """
        if not pos or not self.enabled:
            return False
        return bool(self.rect.collidepoint(pos))

    def state(self, mouse_pos=None, pressed: bool = False) -> str:
        """
        Visual state of the button for the pointer position it is given.

        @param mouse_pos: ``(x, y)`` pointer position or None
        @param pressed: True while the primary mouse button is held down
        @returns One of the ``STATE_*`` names
        """
        state = widget_state(self.rect, mouse_pos, pressed, self.enabled)
        if state == STATE_NORMAL and self.focused:
            return STATE_SELECTED
        return state

    # -- rendering ------------------------------------------------------------
    def surface(self, mouse_pos=None, pressed: bool = False) -> pygame.Surface:
        """
        Render - or reuse the cached render of - this button's plate.

        @param mouse_pos: ``(x, y)`` pointer position or None
        @param pressed: True while the primary mouse button is held down
        @returns Surface containing the painted button
        """
        state = self.state(mouse_pos, pressed)
        if self.kind == "menu":
            return self.factory(self.size, self.label, state, self.font_size)
        return self.factory(self.size, self.label, self.value, state,
                            self.font_size)

    def draw(self, screen, mouse_pos=None, pressed: bool = False) -> None:
        """
        Blit the button onto *screen*.

        @param screen: Destination surface
        @param mouse_pos: ``(x, y)`` pointer position or None
        @param pressed: True while the primary mouse button is held down
        """
        screen.blit(self.surface(mouse_pos, pressed), self.rect)


def make_button_row(actions, kind: str = "menu") -> list:
    """
    Build a row of :class:`Button` objects from ``(action, label)`` pairs.

    @param actions: Iterable of ``(action, label)`` tuples
    @param kind: Button style shared by the row
    @returns List of unplaced buttons, in the order given
    """
    return [Button(action, label, kind=kind) for action, label in actions]


class Dropdown(object):
    """
    Selector that shows the current value on a plate and opens a list on click.

    @ivar rect: Screen-space box of the closed control
    @ivar options: Underlying values the player can switch between
    @ivar open: True while the option list is being shown
    """

    #: Height of one row inside the opened list, in pixels.
    ROW_HEIGHT = 30

    def __init__(self, x: int, y: int, options: list, selected_index: int = 0,
                 key: str = None, size=None, labels: list = None):
        """
        Place a dropdown at ``(x, y)`` offering *options*.

        @param x: Left edge in screen pixels
        @param y: Top edge in screen pixels
        @param options: List of values offered to the player
        @param selected_index: Index of the entry shown initially
        @param key: Setting name this widget edits, used by the options screen
        @param size: ``(w, h)`` of the closed box, defaults to DROPDOWN_SIZE
        @param labels: Display strings, defaults to ``str`` of each option
        """
        self.x = int(x)
        self.y = int(y)
        self.options = list(options or [])
        self.labels = ([str(label) for label in labels] if labels is not None
                       else [str(option) for option in self.options])
        self.size = tuple(size or config.DROPDOWN_SIZE)
        self.rect = pygame.Rect(self.x, self.y, self.size[0], self.size[1])
        self.key = key
        self.selected_index = 0
        self.open = False
        self.enabled = True
        self.select(selected_index)

    # -- value ----------------------------------------------------------------
    @property
    def value(self):
        """Currently selected option value (None when the list is empty)."""
        if not self.options:
            return None
        return self.options[max(0, min(len(self.options) - 1,
                                       self.selected_index))]

    @property
    def label(self) -> str:
        """Text shown on the closed box: the label of the selected option."""
        if not self.labels:
            return ""
        return self.labels[max(0, min(len(self.labels) - 1,
                                      self.selected_index))]


    def set_value(self, value) -> bool:
        """
        Select *value* by identity.

        @param value: Option value to choose
        @returns True when the selection actually changed
        """
        if value in self.options:
            return self.select(self.options.index(value))
        return False

    def select(self, index: int) -> bool:
        """
        Select the option at *index*.

        @param index: Position inside :attr:`options`
        @returns True when the selection actually changed
        """
        if not self.options:
            return False
        clamped = max(0, min(len(self.options) - 1, int(index)))
        changed = clamped != self.selected_index
        self.selected_index = clamped
        return changed

    def cycle(self, step: int = 1):
        """
        Move the selection by *step*, wrapping around at both ends.

        @param step: Positions to move; negative moves upwards
        @returns The newly selected value
        """
        if not self.options:
            return None
        count = len(self.options)
        self.selected_index = (self.selected_index + int(step)) % count
        return self.value

    # -- open state -----------------------------------------------------------

    def close(self) -> None:
        """Hide the option list."""
        self.open = False

    def toggle(self) -> bool:
        """
        Flip the opened state.

        @returns The new value of :attr:`open`
        """
        self.open = (not self.open) if self.options else False
        return self.open

    def option_rects(self) -> list:
        """
        Boxes of every option row in screen coordinates, when opened.

        @returns List of pygame.Rect, empty while the list is closed
        """
        if not self.open:
            return []
        rects = []
        top = self.rect.bottom
        for _ in self.options:
            rects.append(pygame.Rect(self.rect.x, top, self.rect.width,
                                     self.ROW_HEIGHT))
            top += self.ROW_HEIGHT
        return rects


    # -- interaction ----------------------------------------------------------
    def contains(self, pos) -> bool:
        """
        Report whether *pos* hits the box or, while open, one of its rows.

        @param pos: ``(x, y)`` screen coordinate
        @returns True when the dropdown owns that point
        """
        if not pos:
            return False
        if self.rect.collidepoint(pos):
            return True
        return any(rect.collidepoint(pos) for rect in self.option_rects())

    def update(self) -> None:
        """
        Tick the widget; a dropdown is event driven, so this only closes an
        option list whose options disappeared.

        @returns None
        """
        if self.open and not self.options:
            self.open = False

    def handle_click(self, pos: tuple) -> bool:
        """
        Handle a mouse press at *pos*: open the list, or pick a row.

        @param pos: Tuple of ``(mouse_x, mouse_y)``
        @returns True if selection changed
        """
        if not pos or not self.enabled:
            return False
        if self.open:
            for index, rect in enumerate(self.option_rects()):
                if rect.collidepoint(pos):
                    changed = self.select(index)
                    self.close()
                    return changed
            self.close()
            return False
        if self.rect.collidepoint(pos):
            self.toggle()
        return False

    # -- rendering ------------------------------------------------------------
    def state(self, mouse_pos=None, pressed: bool = False) -> str:
        """
        Visual state of the closed box.

        @param mouse_pos: ``(x, y)`` pointer position or None
        @param pressed: True while the primary mouse button is held down
        @returns One of the ``STATE_*`` names
        """
        state = widget_state(self.rect, mouse_pos, pressed, self.enabled)
        if self.open and state == STATE_NORMAL:
            return STATE_SELECTED
        return state

    def draw(self, screen, mouse_pos=None, pressed: bool = False) -> None:
        """
        Draw the closed box, plus the option list on top when opened.

        @param screen: Pygame display Surface
        @param mouse_pos: ``(x, y)`` pointer position or None
        @param pressed: True while the primary mouse button is held down
        """
        box = sprites.create_dropdown_sprite(self.size, self.label,
                                             self.state(mouse_pos, pressed),
                                             self.open)
        screen.blit(box, self.rect)
        if not self.open:
            return
        rows = self.option_rects()
        width = max(self.rect.width, 120)
        panel_size = (width + 8, len(rows) * self.ROW_HEIGHT + 8)
        panel = sprites.create_ui_panel(panel_size, "", 8, 12, 246)
        screen.blit(panel, (self.rect.x - 4, self.rect.bottom + 2))
        for index, row in enumerate(rows):
            state = widget_state(row, mouse_pos, False, True)
            if index == self.selected_index and state == STATE_NORMAL:
                state = STATE_SELECTED
            plate = sprites.create_option_button((width - 8, self.ROW_HEIGHT - 6),
                                                 self.labels[index], "", state)
            screen.blit(plate, (self.rect.x, row.y + 3))


class Slider(object):
    """
    Horizontal value bar the player clicks or drags.

    @ivar rect: Screen-space box of the track
    """

    def __init__(self, x: int, y: int, ratio: float = 0.5, key: str = None,
                 size=None, steps: int = None, show_value: bool = False):
        """
        Place a slider whose track starts at ``(x, y)``.

        @param x: Left edge in screen pixels
        @param y: Top edge in screen pixels
        @param ratio: Initial fill in the 0.0 - 1.0 range
        @param key: Setting name this widget edits
        @param size: ``(w, h)`` of the track, defaults to SLIDER_SIZE
        @param steps: Number of detents, defaults to config.VOLUME_STEPS
        @param show_value: Draw the percentage inside the track
        """
        self.size = tuple(size or config.SLIDER_SIZE)
        self.rect = pygame.Rect(int(x), int(y), self.size[0], self.size[1])
        self.key = key
        self.steps = max(1, int(steps or config.VOLUME_STEPS))
        self.show_value = bool(show_value)
        self.enabled = True
        self.dragging = False
        self._ratio = -1.0
        self.set_ratio(ratio)

    @property
    def ratio(self) -> float:
        """Current fill of the track, snapped to the detent grid."""
        return self._ratio

    def value_text(self) -> str:
        """
        Percentage label matching :attr:`ratio`.

        @returns String such as ``"65%"``
        """
        return "%d%%" % int(round(self._ratio * 100.0))

    def set_ratio(self, ratio) -> bool:
        """
        Snap *ratio* onto the detent grid.

        @param ratio: Candidate value in the 0.0 - 1.0 range
        @returns True when the stored value changed
        """
        snapped = settings_module.quantize_volume(ratio, self.steps)
        changed = snapped != self._ratio
        self._ratio = snapped
        return changed

    def ratio_from_point(self, pos) -> float:
        """
        Convert a pointer position into a position along the track.

        @param pos: ``(x, y)`` screen coordinate
        @returns Ratio in the 0.0 - 1.0 range
        """
        if not pos:
            return self._ratio
        span = max(1, self.rect.width)
        return max(0.0, min(1.0, (pos[0] - self.rect.x) / float(span)))


    def contains(self, pos) -> bool:
        """
        Report whether *pos* is on the track (with a little grab margin).

        @param pos: ``(x, y)`` screen coordinate
        @returns True when the slider owns that point
        """
        if not pos:
            return False
        return bool(self.rect.inflate(0, 14).collidepoint(pos))

    def handle_click(self, pos: tuple) -> bool:
        """
        Jump the handle to the clicked point and start dragging.

        @param pos: Tuple of ``(mouse_x, mouse_y)``
        @returns True when the value changed
        """
        if not self.enabled or not self.contains(pos):
            return False
        self.dragging = True
        return self.set_ratio(self.ratio_from_point(pos))

    def drag(self, pos) -> bool:
        """
        Follow the pointer while the mouse button stays down on the track.

        @param pos: ``(x, y)`` screen coordinate
        @returns True when the value changed
        """
        if not self.dragging or not self.enabled:
            return False
        return self.set_ratio(self.ratio_from_point(pos))

    def release(self) -> None:
        """Stop dragging the handle."""
        self.dragging = False

    def update(self) -> None:
        """Animation tick; sliders are event driven, so nothing to do."""

    def state(self, mouse_pos=None, pressed: bool = False) -> str:
        """
        Visual state of the track.

        @param mouse_pos: ``(x, y)`` pointer position or None
        @param pressed: True while the primary mouse button is held down
        @returns One of the ``STATE_*`` names
        """
        if self.dragging:
            return STATE_PRESSED
        return widget_state(self.rect, mouse_pos, pressed, self.enabled)

    def draw(self, screen, mouse_pos=None, pressed: bool = False) -> None:
        """
        Blit the track onto *screen*.

        @param screen: Destination surface
        @param mouse_pos: ``(x, y)`` pointer position or None
        @param pressed: True while the primary mouse button is held down
        """
        bar = sprites.create_slider_sprite(self.size, self._ratio,
                                           self.state(mouse_pos, pressed),
                                           self.steps,
                                           self.value_text()
                                           if self.show_value else "")
        screen.blit(bar, self.rect)


class Stepper(object):
    """
    ``[-] value [+]`` row for whole-number settings such as the creature count,
    where typing a value would be slower than tapping it.

    @ivar rect: Screen-space box covering the whole row
    """

    #: Width of each arrow button, in pixels.
    ARROW_WIDTH = 40

    def __init__(self, x: int, y: int, value: int = 0, minimum: int = 0,
                 maximum: int = 10, step: int = 1, key: str = None, size=None,
                 value_format: str = "%d"):
        """
        Place the row with its left edge at ``(x, y)``.

        @param x: Left edge in screen pixels
        @param y: Top edge in screen pixels
        @param value: Initial value
        @param minimum: Smallest acceptable value
        @param maximum: Largest acceptable value
        @param step: Amount one tap changes the value by
        @param key: Setting name this widget edits
        @param size: ``(w, h)`` of the row, defaults to ``(220, 36)``
        @param value_format: ``%`` format used for the value plate
        """
        self.size = tuple(size or (220, 36))
        self.rect = pygame.Rect(int(x), int(y), self.size[0], self.size[1])
        self.minimum = int(minimum)
        self.maximum = max(int(minimum), int(maximum))
        self.step = max(1, int(step))
        self.key = key
        self.value_format = value_format or "%d"
        self.enabled = True
        arrow_size = (self.ARROW_WIDTH, self.rect.height)
        self.minus = Button("minus", "-", size=arrow_size, kind="small",
                            font_size=22)
        self.plus = Button("plus", "+", size=arrow_size, kind="small",
                           font_size=22)
        self._value = 0
        self.set_value(value)
        self.place(self.rect.x, self.rect.y)

    def place(self, x: int, y: int, size=None) -> pygame.Rect:
        """
        Position the row and its two arrows.

        @param x: Left edge in screen pixels
        @param y: Top edge in screen pixels
        @param size: Optional ``(w, h)`` to resize the row to
        @returns The row's rect
        """
        if size:
            self.size = (int(size[0]), int(size[1]))
            self.rect.size = self.size
        self.rect.topleft = (int(x), int(y))
        arrow_size = (self.ARROW_WIDTH, self.rect.height)
        self.minus.place(self.rect.x, self.rect.y, arrow_size)
        self.plus.place(self.rect.right - self.ARROW_WIDTH, self.rect.y,
                        arrow_size)
        return self.rect

    @property
    def plate_rect(self) -> pygame.Rect:
        """Box of the value plate sitting between the two arrows."""
        return pygame.Rect(self.minus.rect.right, self.rect.y,
                           max(1, self.rect.width - 2 * self.ARROW_WIDTH),
                           self.rect.height)

    @property
    def value(self) -> int:
        """Current value, kept inside ``[minimum, maximum]``."""
        return self._value

    def value_text(self) -> str:
        """
        Formatted text shown on the value plate.

        @returns String such as ``"12"``
        """
        try:
            return self.value_format % self._value
        except (TypeError, ValueError):
            return str(self._value)

    def _refresh_arrows(self) -> None:
        """Re-enable the arrows to match the current value."""
        self.minus.enabled = self.enabled and self._value > self.minimum
        self.plus.enabled = self.enabled and self._value < self.maximum

    def set_value(self, value) -> bool:
        """
        Clamp *value* into range.

        @param value: Candidate integer
        @returns True when the stored value changed
        """
        try:
            number = int(value)
        except (TypeError, ValueError):
            number = self.minimum
        number = max(self.minimum, min(self.maximum, number))
        changed = number != self._value
        self._value = number
        self._refresh_arrows()
        return changed

    def adjust(self, delta: int) -> bool:
        """
        Move the value by *delta* steps.

        @param delta: Steps to add; negative subtracts
        @returns True when the value changed
        """
        return self.set_value(self._value + int(delta) * self.step)

    def contains(self, pos) -> bool:
        """
        Report whether *pos* is anywhere on the row.

        @param pos: ``(x, y)`` screen coordinate
        @returns True when the stepper owns that point
        """
        if not pos:
            return False
        return bool(self.rect.collidepoint(pos))

    def handle_click(self, pos: tuple) -> bool:
        """
        Handle a press, moving the value when one of the arrows was hit.

        @param pos: Tuple of ``(mouse_x, mouse_y)``
        @returns True when the value changed
        """
        if not self.enabled or not pos:
            return False
        if self.minus.contains(pos):
            return self.adjust(-1)
        if self.plus.contains(pos):
            return self.adjust(1)
        return False

    def update(self) -> None:
        """Animation tick; steppers are event driven, so nothing to do."""
        self._refresh_arrows()

    def draw(self, screen, mouse_pos=None, pressed: bool = False) -> None:
        """
        Blit the arrows and the value plate onto *screen*.

        @param screen: Destination surface
        @param mouse_pos: ``(x, y)`` pointer position or None
        @param pressed: True while the primary mouse button is held down
        """
        plate = sprites.create_option_button(
            (self.plate_rect.width, self.rect.height), "", self.value_text(),
            widget_state(self.plate_rect, mouse_pos, False, self.enabled))
        screen.blit(plate, self.plate_rect)
        self.minus.draw(screen, mouse_pos, pressed)
        self.plus.draw(screen, mouse_pos, pressed)


class Toggle(object):
    """
    On/off switch used for mute and for the "new forest every run" seed flag.

    @ivar rect: Screen-space box of the switch
    """

    def __init__(self, x: int, y: int, checked: bool = False, key: str = None,
                 size=None, on_text: str = "On", off_text: str = "Off"):
        """
        Place the switch at ``(x, y)``.

        @param x: Left edge in screen pixels
        @param y: Top edge in screen pixels
        @param checked: Initial state
        @param key: Setting name this widget edits
        @param size: ``(w, h)`` of the pill, defaults to ``(86, 30)``
        @param on_text: Caption while enabled
        @param off_text: Caption while disabled
        """
        self.size = tuple(size or (86, 30))
        self.rect = pygame.Rect(int(x), int(y), self.size[0], self.size[1])
        self.key = key
        self.on_text = str(on_text)
        self.off_text = str(off_text)
        self.enabled = True
        self._checked = bool(checked)

    @property
    def checked(self) -> bool:
        """True when the switch is in the "on" position."""
        return self._checked

    def value_text(self) -> str:
        """
        Caption matching the current position.

        @returns :attr:`on_text` or :attr:`off_text`
        """
        return self.on_text if self._checked else self.off_text

    def set(self, value) -> bool:
        """
        Move the switch to *value*.

        @param value: Desired position
        @returns True when the position changed
        """
        wanted = bool(value)
        changed = wanted != self._checked
        self._checked = wanted
        return changed

    def toggle(self) -> bool:
        """
        Flip the switch.

        @returns True when the position changed (always, unless disabled)
        """
        if not self.enabled:
            return False
        return self.set(not self._checked)

    def contains(self, pos) -> bool:
        """
        Report whether *pos* lands on the switch.

        @param pos: ``(x, y)`` screen coordinate
        @returns True when the toggle owns that point
        """
        if not pos:
            return False
        return bool(self.rect.collidepoint(pos))

    def handle_click(self, pos: tuple) -> bool:
        """
        Flip the switch when it was clicked.

        @param pos: Tuple of ``(mouse_x, mouse_y)``
        @returns True when the position changed
        """
        if not self.enabled or not self.contains(pos):
            return False
        return self.toggle()

    def update(self) -> None:
        """Animation tick; toggles are event driven, so nothing to do."""

    def state(self, mouse_pos=None, pressed: bool = False) -> str:
        """
        Visual state of the pill.

        @param mouse_pos: ``(x, y)`` pointer position or None
        @param pressed: True while the primary mouse button is held down
        @returns One of the ``STATE_*`` names
        """
        return widget_state(self.rect, mouse_pos, pressed, self.enabled)

    def draw(self, screen, mouse_pos=None, pressed: bool = False) -> None:
        """
        Blit the pill onto *screen*.

        @param screen: Destination surface
        @param mouse_pos: ``(x, y)`` pointer position or None
        @param pressed: True while the primary mouse button is held down
        """
        pill = sprites.create_toggle_sprite(self.size, self._checked,
                                           self.state(mouse_pos, pressed),
                                           self.on_text, self.off_text)
        screen.blit(pill, self.rect)


#: The options screen drives every widget through ``update_setting``, so the
#: switch answers to that verb as well as to :meth:`Toggle.set`.
Toggle.update_setting = Toggle.set


class _Screen(object):
    """
    Shared plumbing for the full-window screens (background, panel, hover).

    @ivar size: ``(w, h)`` of the window the widgets were laid out for
    @ivar panel_rect: Rect of the translucent card the controls sit on
    """

    #: Caption drawn at the top of the card.
    TITLE = config.WINDOW_CAPTION

    def __init__(self, on_sound=None):
        """
        @param on_sound: Callable invoked with an effect name on hover/click
        """
        self.on_sound = on_sound
        self.size = None
        self.panel = None
        self.panel_rect = pygame.Rect(0, 0, 0, 0)
        self._background = None
        self.hovered = None
        self.tick = 0.0

    # -- layout ----------------------------------------------------------------
    def _same_size(self, screen_size) -> bool:
        """
        Report whether the window still measures *screen_size*.

        @param screen_size: ``(w, h)`` reported by the display
        @returns True when nothing has to be re-laid-out
        """
        return (self.size is not None
                and int(screen_size[0]) == self.size[0]
                and int(screen_size[1]) == self.size[1])

    def layout(self, screen_size) -> bool:
        """
        Position every widget for a window of *screen_size*.

        @param screen_size: ``(w, h)`` of the display surface
        @returns True when the layout was rebuilt
        """
        raise NotImplementedError("screens must implement layout()")

    # -- painting --------------------------------------------------------------
    @staticmethod
    def text(value: str, size: int = 22, color_name: str = "ui_text"):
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

    def paint_background(self, screen) -> None:
        """
        Fill *screen* with the cached forest-gradient backdrop.

        @param screen: Destination surface
        """
        if self._background is None or self._background.get_size() != self.size:
            self._background = sprites.create_gradient_background(self.size)
        screen.blit(self._background, (0, 0))

    def dim(self, screen) -> None:
        """
        Darken the whole window so an overlay card reads clearly.

        @param screen: Destination surface
        """
        veil = pygame.Surface(self.size, pygame.SRCALPHA)
        veil.fill((12, 16, 12, 150))
        screen.blit(veil, (0, 0))

    def blit_centred(self, screen, surface, y: int, x: int = None) -> None:
        """
        Blit *surface* horizontally centred on the window at height *y*.

        @param screen: Destination surface
        @param surface: Surface to draw
        @param y: Top edge in screen pixels
        @param x: Optional explicit left edge, overriding the centring
        """
        left = (self.size[0] - surface.get_width()) // 2 if x is None else int(x)
        screen.blit(surface, (left, int(y)))

    # -- hover bookkeeping -----------------------------------------------------
    def reset_hover(self) -> None:
        """Forget which control was hovered so the hover sound plays again."""
        self.hovered = None

    def _sound(self, name: str) -> bool:
        """
        Ask the host to play an effect.

        @param name: Effect name such as ``"hover"``
        @returns True when the host handled it
        """
        return notify_sound(self.on_sound, name)

    def update(self, dt: float = 1.0) -> None:
        """
        Advance animation counters.

        @param dt: Elapsed time measured in 60 Hz frames
        @returns None
        """
        self.tick += max(0.0, float(dt))

    def get_selected_option(self) -> dict:
        """
        Return the values this screen is currently showing.

        @returns Plain :class:`dict` of settings
        """
        return {}


class MenuSystem(_Screen):
    """
    Main menu: the game's title card plus the three entry points into it.

    @ivar buttons: The :class:`Button` objects, in draw order
    @ivar selected_button_index: Index the keyboard navigation sits on
    """

    TITLE = config.WINDOW_CAPTION
    SUBTITLE = "Find every creature hiding in the trees"
    #: ``(action, caption)`` pairs turned into buttons.
    BUTTON_DEFS = (
        (ACTION_START, "New Expedition"),
        (ACTION_OPTIONS, "Options"),
        (ACTION_EXIT, "Quit"),
    )
    #: Footer hints, so a first-time player knows the controls.
    HELP_LINES = (
        "Walk with WASD or the arrow keys",
        "Press SPACE beside a hiding place to look closer",
        "Press ESC to pause the search",
    )

    def __init__(self, settings=None, on_sound=None):
        """
        @param settings: Optional :class:`settings.GameSettings` to report back
        @param on_sound: Callable invoked with an effect name on hover/click
        """
        _Screen.__init__(self, on_sound)
        self.settings = settings
        self.buttons = make_button_row(self.BUTTON_DEFS)
        self.selected_button_index = 0
        self.subtitle_text = None
        self.help_surfaces = []
        self.layout(FALLBACK_SIZE)

    # -- layout ----------------------------------------------------------------
    def layout(self, screen_size) -> bool:
        """
        Centre the title card and stack the buttons inside it.

        @param screen_size: ``(w, h)`` of the display surface
        @returns True when the layout was rebuilt
        """
        if self._same_size(screen_size):
            return False
        self.size = (int(screen_size[0]), int(screen_size[1]))
        width, height = self.size
        title_size = int(max(34, min(56, height * 0.09)))
        button_width = int(max(220, min(340, width * 0.36)))
        button_height = int(max(48, min(62, height * 0.09)))
        gap = int(button_height * 0.42)
        card_width = int(max(button_width + 96, min(width - 40, 470)))
        card_height = int(min(height - 60,
                              (button_height + gap) * len(self.BUTTON_DEFS)
                              + title_size + 150))
        self.panel_rect = pygame.Rect((width - card_width) // 2,
                                      (height - card_height) // 2,
                                      card_width, card_height)
        self.panel = sprites.create_ui_panel(self.panel_rect.size, self.TITLE,
                                             18, title_size)
        self.subtitle_text = self.text(self.SUBTITLE, 20, "ui_text_dim")
        self.help_surfaces = [self.text(line, 17, "ui_text_dim")
                              for line in self.HELP_LINES]
        top = self.panel_rect.top + title_size + 74
        left = self.panel_rect.centerx - button_width // 2
        for button in self.buttons:
            button.place(left, top, (button_width, button_height))
            top += button_height + gap
        self.reset_hover()
        return True

    # -- painting --------------------------------------------------------------
    def draw(self, screen, mouse_pos=None) -> None:
        """
        Render the menu.

        @param screen: Pygame display Surface
        @param mouse_pos: ``(x, y)`` pointer position; queried when None
        """
        if not self._same_size(screen.get_size()):
            self.layout(screen.get_size())
        pointer = mouse_pos if mouse_pos is not None else pygame.mouse.get_pos()
        self.paint_background(screen)
        screen.blit(self.panel, self.panel_rect)
        subtitle_top = self.panel_rect.top + self.buttons[0].rect.height - 8
        self.blit_centred(screen, self.subtitle_text, subtitle_top)
        pressed = False
        try:
            pressed = bool(pygame.mouse.get_pressed(3)[0])
        except pygame.error:  # pragma: no cover - pointer state unavailable
            pressed = False
        for button in self.buttons:
            button.draw(screen, pointer, pressed)
        line_top = self.size[1] - 24
        for surface in reversed(self.help_surfaces):
            line_top -= surface.get_height() + 4
            self.blit_centred(screen, surface, line_top)


    # -- input -----------------------------------------------------------------
    def _widget_at(self, mouse_pos):
        """
        Find the button sitting under the pointer.

        @param mouse_pos: ``(x, y)`` screen coordinate
        @returns The button there, or None
        """
        for button in self.buttons:
            if button.contains(mouse_pos):
                return button
        return None

    def _track_hover(self, mouse_pos) -> None:
        """
        Play the hover blip when the pointer moves onto a new button.

        @param mouse_pos: ``(x, y)`` screen coordinate
        """
        button = self._widget_at(mouse_pos)
        action = button.action if button is not None else None
        if action == self.hovered:
            return
        self.hovered = action
        if button is not None:
            self.selected_button_index = self.buttons.index(button)
            self._set_focus(None)
            self._sound(SOUND_HOVER)

    def _set_focus(self, button) -> None:
        """
        Show the keyboard selection ring on *button*; None clears every ring.

        @param button: Button to highlight, or None
        """
        for candidate in self.buttons:
            candidate.focused = candidate is button

    def _move_selection(self, delta: int) -> None:
        """
        Move the keyboard selection by *delta* buttons.

        @param delta: Positions to move; negative moves up the list
        """
        count = len(self.buttons)
        if not count:
            return
        self.selected_button_index = ((self.selected_button_index + delta)
                                      % count)
        self._set_focus(self.buttons[self.selected_button_index])
        self._sound(SOUND_HOVER)

    def _activate(self, button) -> str:
        """
        Click *button* on the player's behalf.

        @param button: Button to run, or None
        @returns The action string the host should handle
        """
        if button is None or not button.enabled:
            return ACTION_NONE
        self._sound(SOUND_CLICK)
        self.selected_button_index = self.buttons.index(button)
        return button.action

    def handle_event(self, event, mouse_pos=None) -> str:
        """
        Route one pygame event through the menu.

        @param event: pygame event to inspect
        @param mouse_pos: ``(x, y)`` pointer position, queried when None
        @returns An ``ACTION_*`` string, or :data:`ACTION_NONE`
        """
        if event is None:
            return ACTION_NONE
        kind = getattr(event, "type", None)
        if mouse_pos is None and kind in (pygame.MOUSEMOTION,
                                          pygame.MOUSEBUTTONDOWN,
                                          pygame.MOUSEBUTTONUP):
            mouse_pos = getattr(event, "pos", None) or pygame.mouse.get_pos()
        if kind == pygame.MOUSEMOTION:
            self._track_hover(mouse_pos)
            return ACTION_NONE
        if kind == pygame.MOUSEBUTTONDOWN and getattr(event, "button", 1) == 1:
            self._track_hover(mouse_pos)
            return self._activate(self._widget_at(mouse_pos))
        if kind == pygame.KEYDOWN:
            code = getattr(event, "key", 0)
            if code in (pygame.K_UP, pygame.K_w):
                self._move_selection(-1)
            elif code in (pygame.K_DOWN, pygame.K_s, pygame.K_TAB):
                self._move_selection(1)
            elif code in (pygame.K_RETURN, pygame.K_KP_ENTER, pygame.K_SPACE):
                return self._activate(
                    self.buttons[self.selected_button_index])
        return ACTION_NONE

    def handle_input(self, event) -> str:
        """
        Process input events and return the action string they trigger.

        @param event: Pygame Event object
        @returns Action name or empty string if no action
        """
        return self.handle_event(event, pygame.mouse.get_pos())

    def get_selected_option(self) -> dict:
        """
        Return the settings the menu is offering the player.

        @returns Copy of the live settings dictionary, or an empty dict
        """
        getter = getattr(self.settings, "as_dict", None)
        if callable(getter):
            return getter()
        return {}

    def status(self) -> dict:
        """
        Debug snapshot of the menu's state.

        @returns Dict describing the hovered action, selection and size
        """
        return {"hovered": self.hovered,
                "selected": self.selected_button_index,
                "size": self.size,
                "actions": [button.action for button in self.buttons]}


def place_widget(widget, x: int, y: int, size=None):
    """
    Move a widget, using its own ``place`` when it has one.

    @param widget: Widget to position, skipped when None
    @param x: Left edge in screen pixels
    @param y: Top edge in screen pixels
    @param size: Optional ``(w, h)`` to resize the widget to
    @returns The widget's rect, or None when there was no widget
    """
    if widget is None:
        return None
    if hasattr(widget, 'place'):
        return widget.place(x, y, size)
    if size:
        widget.size = (int(size[0]), int(size[1]))
        widget.rect.size = widget.size
    widget.rect.topleft = (int(x), int(y))
    return widget.rect


def pointer_pressed() -> bool:
    """
    Report whether the primary mouse button is down, tolerating no display.

    @returns True while the left button is held
    """
    try:
        return bool(pygame.mouse.get_pressed(3)[0])
    except (pygame.error, IndexError):  # pragma: no cover - headless session
        return False


class OptionsMenu(_Screen):
    """
    Options screen: edits a *draft* copy of the settings.

    Nothing the player taps becomes live until :meth:`apply_settings` runs, so
    "Back" can throw the edits away, and every widget is rebuilt from the stored
    values whenever the screen is opened again.

    @ivar current_settings: The draft values being edited (contract attribute)
    @ivar widgets: ``{setting key: widget}`` of the value controls
    @ivar buttons: The footer buttons (apply / back)
    """

    TITLE = "Options"
    CONTROLS_TITLE = "Controls"
    #: ``(setting key, caption, widget kind, help line)`` for the value rows.
    ROWS = (
        ('resolution_label', 'Window', 'resolution',
         'Fullscreen uses your desktop resolution'),
        ('creature_count', 'Creatures', 'count',
         'How many creatures are hidden each expedition'),
        ('difficulty', 'Difficulty', 'difficulty',
         'How often a hidden creature slips to a new nook'),
        ('spawn_rate', 'Creature Pace', 'spawn_rate',
         'How quickly wandering creatures move between nooks'),
        ('music_volume', 'Music', 'volume',
         'Level of the exploration soundtrack'),
        ('sfx_volume', 'Sound Effects', 'volume',
         'Level of buttons, splashes and discovery chimes'),
        ('muted', 'Mute Audio', 'toggle',
         'Silence the music and every effect'),
        ('seed', 'Forest Seed', 'seed',
         'Random grows a new forest; Replay regrows this one'),
    )
    #: ``(action, caption)`` pairs for the re-bindable keys.
    BINDING_LABELS = (('up', 'Move Up'), ('down', 'Move Down'),
                      ('left', 'Move Left'), ('right', 'Move Right'),
                      ('check', 'Look / Check / Lasso'),
                      ('pause', 'Pause'))
    #: ``(action, caption)`` footer buttons.
    FOOTER = ((ACTION_APPLY, 'Apply and Save'), (ACTION_BACK, 'Back'))
    #: Reminder shown on the status line while edits are unapplied.
    DIRTY_MESSAGE = 'Changes not applied yet'

    #: ``(w, h)`` of each value widget, keyed by row kind.
    WIDGET_SIZES = {
        'resolution': (176, 32),
        'count': (200, 36),
        'difficulty': (176, 32),
        'spawn_rate': (176, 32),
        'volume': (196, 24),
        'toggle': (96, 30),
        'seed': (132, 30),
    }

    def __init__(self, current_settings=None, on_sound=None, on_rebind=None):
        """
        @param current_settings: :class:`settings.GameSettings` **or** a plain
            settings dictionary; a dictionary is upgraded to a real settings
            object so validation and persistence behave the same either way
        @param on_sound: Callable invoked with an effect name on hover/click
        @param on_rebind: Callable ``(action, key_name)`` fired after a key was
            re-bound, so the app can refresh its :class:`InputManager`
        """
        _Screen.__init__(self, on_sound)
        self.on_rebind = on_rebind
        if hasattr(current_settings, 'draft_dict'):
            self.settings_obj = current_settings
        else:
            merged = dict(config.DEFAULT_SETTINGS)
            merged.update(dict(current_settings or {}))
            self.settings_obj = settings_module.GameSettings(merged)
        self.current_settings = self.settings_obj.draft_dict()
        self.values = self.current_settings
        self.widgets = {}
        self.rows = []
        self.binding_rows = []
        self.buttons = make_button_row(self.FOOTER, kind='option')
        self.listening_action = None
        self.current_seed = None
        self.message = ''
        self.dirty = False
        self.dragged = None
        self.help_lines = {}
        self.controls_caption = None
        self._build_widgets()
        self.layout(FALLBACK_SIZE)

    # -- widget construction ---------------------------------------------------
    def _make_widget(self, key: str, kind: str):
        """
        Build the control that edits *key*.

        @param key: Setting name
        @param kind: Row kind taken from :data:`ROWS`
        @returns A widget instance, or None for an unhandled kind
        """
        size = self.WIDGET_SIZES.get(kind)
        value = self.values.get(key)
        if kind == 'resolution':
            labels = settings_module.resolution_labels()
            return Dropdown(0, 0, labels, key=key, size=size, labels=labels)
        if kind == 'count':
            return Stepper(0, 0, value=value, key=key, size=size,
                           minimum=config.MIN_CREATURE_COUNT,
                           maximum=config.MAX_CREATURE_COUNT)
        if kind == 'difficulty':
            return Dropdown(0, 0, list(config.DIFFICULTIES), key=key, size=size)
        if kind == 'spawn_rate':
            return Dropdown(0, 0, list(config.CREATURE_SPAWN_RATES), key=key,
                            size=size)
        if kind == 'volume':
            return Slider(0, 0, ratio=value, key=key, size=size,
                          show_value=True)
        if kind == 'toggle':
            return Toggle(0, 0, checked=value, key=key, size=size,
                          on_text='On', off_text='Off')
        if kind == 'seed':
            return Toggle(0, 0, checked=value is None, key=key, size=size,
                          on_text='Random', off_text='Replay')
        return None

    def _build_widgets(self) -> None:
        """(Re)create every row control from :attr:`values`."""
        self.widgets = {}
        self.rows = []
        self.help_lines = {}
        for key, caption, kind, help_text in self.ROWS:
            widget = self._make_widget(key, kind)
            if widget is not None:
                self.widgets[key] = widget
            self.rows.append((key, caption, kind, help_text, widget))
            self.help_lines[key] = help_text
        self.binding_rows = []
        for action, caption in self.BINDING_LABELS:
            button = Button(KEY_ROW_PREFIX + action, caption, kind='option',
                            font_size=18)
            self.binding_rows.append((action, button))
            self.help_lines[KEY_ROW_PREFIX + action] = \
                'Click, then press the key you want to use'
        self._sync_widgets()

    def _binding_text(self, action: str) -> str:
        """
        Key caption for *action*, or the "press a key" prompt while capturing.

        @param action: Bindable action name
        @returns Text to show on the binding button
        """
        if self.listening_action == action:
            return 'Press a key...'
        bindings = self.values.get('key_bindings') or {}
        return input_manager.display_key_name(bindings.get(action, ''))

    def _refresh_binding_labels(self) -> None:
        """Re-caption every binding button from the draft values."""
        for action, button in self.binding_rows:
            button.value = self._binding_text(action)
            button.focused = self.listening_action == action

    def _sync_widgets(self) -> None:
        """Push :attr:`values` into every widget without logging a change."""
        for key, widget in self.widgets.items():
            value = self.values.get(key)
            if key == 'resolution_label':
                label = (config.FULLSCREEN_LABEL
                         if self.values.get('fullscreen') else value)
                widget.set_value(label)
            elif isinstance(widget, Stepper):
                widget.set_value(value)
            elif isinstance(widget, Slider):
                widget.set_ratio(value)
            elif isinstance(widget, Toggle):
                widget.set(bool(value) if key != 'seed' else value is None)
            else:
                widget.set_value(value)
        self._refresh_binding_labels()

    # -- editing ---------------------------------------------------------------
    def stage(self, values: dict = None) -> dict:
        """
        Load the draft the widgets edit; call this when the screen opens.

        @param values: Explicit draft, defaults to the settings object's draft
        @returns The draft dictionary now shown on screen
        """
        self.close_dropdowns()
        self.listening_action = None
        self.dragged = None
        self.dirty = False
        self.message = ''
        if values is None:
            values = self.settings_obj.draft_dict()
        self.current_settings = dict(values)
        self.values = self.current_settings
        self._sync_widgets()
        return self.get_selected_option()

    def update_setting(self, key: str, value) -> bool:
        """
        Validate and store one draft value.

        @param key: Setting name (resolution_label, creature_count, ...)
        @param value: New value for the setting
        @returns True when the value was accepted
        """
        try:
            normalised = settings_module.GameSettings.coerce(key, value)
        except (ValueError, TypeError) as exc:
            _logger.warning("Options rejected %s=%r (%s)", key, value, exc)
            return False
        self.values[key] = normalised
        if key == 'resolution_label':
            full = str(normalised).strip().lower() == \
                config.FULLSCREEN_LABEL.lower()
            self.values['fullscreen'] = full
            self.settings_obj.set('fullscreen', full, draft=True)
        self.settings_obj.set(key, normalised, draft=True)
        if key == 'seed' and normalised is not None:
            self.current_seed = int(normalised)
        self.dirty = True
        self._sync_widgets()
        return True

    def set_binding(self, action: str, key_name: str) -> bool:
        """
        Re-point one action at a new key inside the draft bindings.

        @param action: Bindable action name from config.BINDABLE_ACTIONS
        @param key_name: Key name such as ``"space"``
        @returns True when the binding was accepted
        """
        if action not in settings_module.BINDABLE_ACTIONS:
            _logger.warning("Cannot bind unknown action %r", action)
            return False
        bindings = dict(self.values.get('key_bindings') or {})
        bindings[action] = str(key_name)
        merged = settings_module.GameSettings.merge_bindings(
            config.DEFAULT_KEY_BINDINGS, bindings)
        if not self.update_setting('key_bindings', merged):
            return False
        if callable(self.on_rebind):
            try:
                self.on_rebind(action, merged[action])
            except Exception as exc:  # pragma: no cover - defensive
                _logger.debug("Re-bind callback failed for %s (%s)", action,
                              exc)
        return True

    def _commit_widget(self, key: str) -> bool:
        """
        Copy one widget's state into the draft settings.

        @param key: Setting name the widget edits
        @returns True when a value was accepted
        """
        widget = self.widgets.get(key)
        if widget is None:
            return False
        if key == 'resolution_label':
            return self.update_setting(key, widget.value)
        if isinstance(widget, Stepper):
            return self.update_setting(key, widget.value)
        if isinstance(widget, Slider):
            return self.update_setting(key, widget.ratio)
        if isinstance(widget, Toggle) and key == 'seed':
            return self.update_setting(
                key, None if widget.checked else (self.current_seed or 1))
        if isinstance(widget, Toggle):
            return self.update_setting(key, widget.checked)
        return self.update_setting(key, widget.value)

    def get_selected_option(self) -> dict:
        """
        Return the draft settings dictionary currently on screen.

        @returns Copy of every pending setting
        """
        return dict(self.values)

    def apply_settings(self) -> dict:
        """
        Promote the draft into the live settings.

        @returns The newly live settings dictionary
        """
        self.close_dropdowns()
        self.listening_action = None
        self.dragged = None
        applied = self.settings_obj.commit(self.values)
        self.current_settings = self.settings_obj.draft_dict()
        self.values = self.current_settings
        self.dirty = False
        self.message = 'Settings applied'
        self._sync_widgets()
        _logger.info("Options applied: %r", applied)
        return applied

    def revert(self) -> dict:
        """
        Throw the pending edits away and show the live values again.

        @returns The restored draft dictionary
        """
        self.close_dropdowns()
        self.listening_action = None
        self.dragged = None
        self.current_settings = self.settings_obj.revert()
        self.values = self.current_settings
        self.dirty = False
        self.message = ''
        self._sync_widgets()
        return dict(self.values)

    def changed(self) -> list:
        """
        List the settings whose draft value differs from the live value.

        @returns Sorted list of changed setting names
        """
        return self.settings_obj.changed()

    def close_dropdowns(self) -> None:
        """Close every opened dropdown and drop any active slider drag."""
        for widget in self.widgets.values():
            closer = getattr(widget, 'close', None)
            if callable(closer):
                widget.close()
            releaser = getattr(widget, 'release', None)
            if callable(releaser):
                widget.release()
        self.dragged = None

    # -- key re-binding ---------------------------------------------------------
    def start_rebinding(self, action: str) -> bool:
        """
        Ask the player to press the key they want to use for *action*.

        @param action: Bindable action name
        @returns True when the screen started listening for a key
        """
        if action not in settings_module.BINDABLE_ACTIONS:
            return False
        self.listening_action = action
        self.close_dropdowns()
        self._refresh_binding_labels()
        self.message = 'Press a key for %s (ESC cancels)' % (
            dict(self.BINDING_LABELS).get(action, action))
        return True

    def cancel_rebinding(self) -> None:
        """Stop listening for a re-bind key without changing anything."""
        if self.listening_action is None:
            return
        self.listening_action = None
        self.message = ''
        self._refresh_binding_labels()

    def capture_key(self, event):
        """
        Consume a key press while a re-bind is pending.

        @param event: pygame event to inspect
        @returns ``(action, key_name)`` when a key was captured, else None
        """
        action = self.listening_action
        if not action or getattr(event, 'type', None) != pygame.KEYDOWN:
            return None
        name = input_manager.key_name_for(getattr(event, 'key', 0))
        self.cancel_rebinding()
        if not name:
            self.message = 'That key could not be used'
            return None
        if self.set_binding(action, name):
            self.message = 'Bound %s to %s' % (action, name)
            return (action, name)
        self.message = 'Could not bind %s' % action
        return None

    # -- layout ----------------------------------------------------------------
    def layout(self, screen_size) -> bool:
        """
        Arrange two columns inside a card: settings on the left, keys on the
        right, apply/back along the bottom.

        @param screen_size: ``(w, h)`` of the display surface
        @returns True when the layout was rebuilt
        """
        if self._same_size(screen_size):
            return False
        self.size = (int(screen_size[0]), int(screen_size[1]))
        width, height = self.size
        title_size = int(max(26, min(38, height * 0.055)))
        margin = 22
        column_gap = 26
        footer_height = 56
        card_width = int(min(width - 20, 880))
        max_rows = max(1, len(self.rows), len(self.binding_rows) + 1)
        row_height = int(max(34, min(48, (height - 230) / float(max_rows))))
        card_height = int(min(height - 20,
                              title_size + 74 + row_height * max_rows
                              + footer_height + 30))
        self.panel_rect = pygame.Rect((width - card_width) // 2,
                                      (height - card_height) // 2,
                                      card_width, card_height)
        self.panel = sprites.create_ui_panel(self.panel_rect.size, self.TITLE,
                                             18, title_size)
        column_width = int((card_width - 2 * margin - column_gap) / 2)
        top = self.panel_rect.top + title_size + 40
        left_x = self.panel_rect.left + margin
        right_x = left_x + column_width + column_gap
        self.row_height = row_height
        self.column_width = column_width
        self.top = top
        self.caption_size = title_size
        self.row_rects = {}
        self._captions = {}
        for index, entry in enumerate(self.rows):
            key, caption, kind, help_text, widget = entry
            size = widget.size if widget is not None else (0, 0)
            y = top + index * row_height
            widget_x = left_x + column_width - size[0]
            widget_y = y + (row_height - size[1]) // 2
            place_widget(widget, widget_x, widget_y)
            caption_rect = pygame.Rect(left_x, y,
                                       max(60, column_width - size[0] - 12),
                                       row_height)
            self.row_rects[key] = (caption_rect,
                                   pygame.Rect(widget_x, widget_y, *size))
            self._captions[key] = self.text(caption, 19)
        self.controls_caption = self.text(self.CONTROLS_TITLE, 20, "gold")
        self.controls_rect = pygame.Rect(right_x, top - 4, column_width, 26)
        binding_top = top + 30
        self.binding_rects = []
        for offset, (action, button) in enumerate(self.binding_rows):
            y = binding_top + offset * row_height
            button.place(right_x, y, (column_width, min(row_height - 4, 40)))
            self.binding_rects.append((action, button.rect.copy()))
        self.status_rect = pygame.Rect(left_x,
                                       self.panel_rect.bottom - footer_height
                                       - 28, card_width - 2 * margin, 24)
        button_width = int(min(230, (card_width - 2 * margin - 16) / 2))
        button_top = self.panel_rect.bottom - footer_height + 6
        for offset, button in enumerate(self.buttons):
            button.place(left_x + offset * (button_width + 16), button_top,
                         (button_width, 42))
        self.reset_hover()
        return True

    # -- painting --------------------------------------------------------------
    def draw(self, screen, mouse_pos=None) -> None:
        """
        Render the options screen.

        @param screen: Pygame display Surface
        @param mouse_pos: ``(x, y)`` pointer position; queried when None
        """
        if not self._same_size(screen.get_size()):
            self.layout(screen.get_size())
        pointer = mouse_pos if mouse_pos is not None else pygame.mouse.get_pos()
        pressed = pointer_pressed()
        self.paint_background(screen)
        screen.blit(self.panel, self.panel_rect)
        for key, (caption_rect, _widget_rect) in self.row_rects.items():
            surface = self._captions.get(key)
            if surface is not None:
                screen.blit(surface, (caption_rect.x,
                                      caption_rect.centery
                                      - surface.get_height() // 2))
        for widget in self.widgets.values():
            widget.draw(screen, pointer, pressed)
        self.blit_centred(screen, self.controls_caption, self.controls_rect.y,
                          x=self.controls_rect.x)
        for _action, button in self.binding_rows:
            button.draw(screen, pointer, pressed)
        status = self.message or (self.DIRTY_MESSAGE if self.dirty else
                                  self.help_lines.get(
                                      self._hover_key_text(), ''))
        if status:
            surface = self.text(status, 17,
                                "gold" if self.message else "ui_text_dim")
            screen.blit(surface, (self.status_rect.x,
                                  self.status_rect.centery
                                  - surface.get_height() // 2))
        for button in self.buttons:
            button.draw(screen, pointer, pressed)
        for widget in self.widgets.values():
            if getattr(widget, 'open', False):
                widget.draw(screen, pointer, pressed)

    # -- input -----------------------------------------------------------------
    def _hover_id(self, mouse_pos):
        """
        Identify the control sitting under the pointer.

        @param mouse_pos: ``(x, y)`` screen coordinate
        @returns Hashable identity tuple, or None when nothing is hovered
        """
        if not mouse_pos:
            return None
        for key, widget in self.widgets.items():
            tester = getattr(widget, 'contains', None)
            if not callable(tester) or not tester(mouse_pos):
                continue
            if isinstance(widget, Stepper):
                if widget.minus.contains(mouse_pos):
                    return ('stepper', key, 'minus')
                if widget.plus.contains(mouse_pos):
                    return ('stepper', key, 'plus')
            return ('widget', key)
        for action, button in self.binding_rows:
            if button.contains(mouse_pos):
                return (KEY_ROW_PREFIX, action)
        for button in self.buttons:
            if button.contains(mouse_pos):
                return ('button', button.action)
        return None

    def _hover_key_text(self) -> str:
        """
        Help-text lookup key of the control currently hovered.

        @returns A key of :attr:`help_lines`, or an empty string
        """
        identity = self.hovered or ()
        if len(identity) == 2 and identity[0] in ('widget', KEY_ROW_PREFIX):
            return identity[1]
        return ''

    def _track_hover(self, mouse_pos) -> None:
        """
        Play the hover blip when the pointer reaches a new control.

        @param mouse_pos: ``(x, y)`` screen coordinate
        """
        identity = self._hover_id(mouse_pos)
        if identity == self.hovered:
            return
        self.hovered = identity
        if identity is not None:
            self._sound(SOUND_HOVER)

    def handle_event(self, event, mouse_pos=None) -> str:
        """
        Route one pygame event through the options screen.

        @param event: pygame event to inspect
        @param mouse_pos: ``(x, y)`` pointer position, queried when None
        @returns :data:`ACTION_APPLY`, :data:`ACTION_BACK`,
            :data:`ACTION_REBIND` or :data:`ACTION_NONE`
        """
        if event is None:
            return ACTION_NONE
        kind = getattr(event, "type", None)
        if mouse_pos is None and kind in (pygame.MOUSEMOTION,
                                          pygame.MOUSEBUTTONDOWN,
                                          pygame.MOUSEBUTTONUP):
            mouse_pos = getattr(event, "pos", None) or pygame.mouse.get_pos()
        if kind == pygame.KEYDOWN:
            return self._handle_keydown(getattr(event, "key", 0))
        if kind == pygame.MOUSEMOTION:
            self._track_hover(mouse_pos)
            if self.dragged is not None:
                widget = self.widgets.get(self.dragged)
                if widget is not None and widget.drag(mouse_pos):
                    self._commit_widget(self.dragged)
            return ACTION_NONE
        if kind == pygame.MOUSEBUTTONUP and getattr(event, "button", 1) == 1:
            if self.dragged is not None:
                widget = self.widgets.get(self.dragged)
                if widget is not None:
                    widget.release()
                self.dragged = None
            return ACTION_NONE
        if kind == pygame.MOUSEBUTTONDOWN and getattr(event, "button", 1) == 1:
            return self._handle_click(mouse_pos)
        return ACTION_NONE

    def _handle_keydown(self, code: int) -> str:
        """
        Interpret one key press on the options screen.

        @param code: pygame key constant from the event
        @returns The action the host should handle, or :data:`ACTION_NONE`
        """
        if self.listening_action:
            if code in (pygame.K_ESCAPE, pygame.K_BACKSPACE):
                self.cancel_rebinding()
                return ACTION_NONE
            self._sound(SOUND_CLICK)
            self.capture_key(pygame.event.Event(pygame.KEYDOWN, key=code))
            return ACTION_REBIND
        if code in (pygame.K_ESCAPE, pygame.K_BACKSPACE):
            self._sound(SOUND_CLICK)
            return ACTION_BACK
        if code in (pygame.K_RETURN, pygame.K_KP_ENTER):
            self._sound(SOUND_CLICK)
            return ACTION_APPLY
        return ACTION_NONE

    def _handle_click(self, mouse_pos) -> str:
        """
        Interpret one left click anywhere on the options screen.

        @param mouse_pos: ``(x, y)`` screen coordinate
        @returns The action the host should handle, or :data:`ACTION_NONE`
        """
        self._track_hover(mouse_pos)
        for button in self.buttons:
            if button.contains(mouse_pos):
                self._sound(SOUND_CLICK)
                self.close_dropdowns()
                return button.action
        for action, button in self.binding_rows:
            if button.contains(mouse_pos):
                self._sound(SOUND_CLICK)
                self.start_rebinding(action)
                return ACTION_REBIND
        for key, widget in self.widgets.items():
            tester = getattr(widget, 'contains', None)
            if not callable(tester) or not tester(mouse_pos):
                continue
            changed = widget.handle_click(mouse_pos)
            if isinstance(widget, Slider):
                self.dragged = key if widget.dragging else None
            if changed:
                self._commit_widget(key)
            self._sound(SOUND_CLICK)
            return ACTION_NONE
        self.close_dropdowns()
        return ACTION_NONE

    def handle_input(self, event) -> str:
        """
        Process input events and return the action string they trigger.

        @param event: Pygame Event object
        @returns Action name or empty string if no action
        """
        return self.handle_event(event, pygame.mouse.get_pos())

    def update(self, dt: float = 1.0) -> None:
        """
        Tick the screen and every widget on it.

        @param dt: Elapsed time measured in 60 Hz frames
        @returns None
        """
        _Screen.update(self, dt)
        for widget in self.widgets.values():
            widget.update()

    def status(self) -> dict:
        """
        Debug snapshot of the options screen.

        @returns Dict describing the pending values and their state
        """
        return {"size": self.size,
                "dirty": self.dirty,
                "listening": self.listening_action,
                "hovered": self.hovered,
                "changed": self.changed(),
                "values": dict(self.values)}
