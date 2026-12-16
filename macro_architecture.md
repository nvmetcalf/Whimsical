# Whimsical Forest - Macro Architecture Document

## 1. SYSTEM BOUNDARIES

### Core Modules (7 files)
| Module | Purpose | Dependencies |
|--------|---------|--------------|
| `main.py` | Game loop orchestrator, audio generation, entry point | config, game_state, menu, player, creature, sprites |
| `config.py` | Global constants: screen, colors, speeds, key bindings | None (base configuration) |
| `game_state.py` | State machine management (MENU/PLAYING/PAUSED/OPTIONS/GAME_OVER) | None |
| `menu.py` | UI menu system with dropdowns and button handling | config, sprites |
| `player.py` | Player movement, input handling, notifications | config, sprites |
| `creature.py` | Creature spawning, AI movement, scoring | config, sprites |
| `sprites.py` | Sprite generation functions for all game objects | config |

### Audio System Boundaries
| Component | Purpose | Format | Loop Duration |
|-----------|---------|--------|---------------|
| Main Theme | Menu background music | Pygame Sound (array-based) | 60+ seconds |
| Gameplay Music | Exploration music | Pygame Sound (array-based) | 60+ seconds |
| Hover Sound | Button hover effect | Pygame Sound (short) | <1 second |
| Click Sound | Button click effect | Pygame Sound (short) | <1 second |
| Happy Alert | Creature found sound | Pygame Sound (short) | <2 seconds |

### Sprite Generation Boundaries
| Category | Objects | Functions |
|----------|---------|-----------|
| Terrain | Trees, Roads, Rivers, Bridges, Boulders | create_tree_sprite(), create_road_sprite(), create_river_sprite(), create_bridge_sprite(), create_boulder_sprite() |
| Characters | Player, Creatures | create_player_sprite(), create_creature_sprite(creature_type) |
| UI Elements | Menu buttons, Option buttons, Notifications | create_menu_button(), create_option_button(), create_notification_sprite() |

### Configuration Layers
| Layer | Settings | Default Values |
|-------|----------|----------------|
| Screen | Resolution, FPS | 800x600, 60 FPS |
| Gameplay | Player speed, creature count, spawn rates | PLAYER_SPEED=4, DEFAULT_CREATURE_COUNT=10 |
| Key Bindings | Movement, check, pause | WASD/Arrows, Space, ESC |
| Colors | 20+ named colors | RGB tuples |

### Client/Server Boundaries
- **Single-player only** - No network communication
- **Local resource loading** - All sprites and sounds generated procedurally
- **File-based configuration** - config.py as single source of truth

### Game State Contract (game_state.py)
```python
class GameState:
    # Constants
    MENU = "menu"
    PLAYING = "playing"
    PAUSED = "paused"
    OPTIONS = "options"
    GAME_OVER = "game_over"
    
    # Methods
    change_state(new_state: str) -> None
    resume_previous_state() -> None
    is_playing() -> bool
    is_menu() -> bool
    is_paused() -> bool
    is_options() -> bool
    is_game_over() -> bool
```

### Player Contract (player.py)
```python
class Player:
    # Properties
    sprite: pygame.Surface
    rect: pygame.Rect  # center=(x, y), size=PLAYER_SIZE
    speed: int  # PLAYER_SPEED = 4
    direction: tuple(int, int)  # (dx, dy)
    facing: str  # "up", "down", "left", "right"
    notifications: list[[str, int]]  # [[text, frames_remaining], ...]
    
    # Methods
    handle_input(keys: dict) -> None  # WASD/Arrow key handling
    update() -> None  # Apply direction to rect position
    add_notification(text: str) -> None  # Add "+1" or score text
    update_notifications() -> None  # Decrement frame counters
    get_notifications() -> list  # Return copy of notifications list
    draw(screen: pygame.Surface) -> None  # Render player + notifications
```

### Creature Contract (creature.py)
```python
class Creature:
    # Properties
    sprite: pygame.Surface
    rect: pygame.Rect  # center=(x, y), size=CREATURE_SIZE
    creature_type: str  # "unicorn", "dragon", "fairy", etc.
    speed: int  # CREATURE_SPEED = 2
    direction: tuple(int, int)  # (dx, dy)
    move_timer: int  # Frames until next direction change
    score_value: int  # 5-30 based on creature type
    
    # Methods
    update(screen_width: int, screen_height: int) -> None  # AI movement
    _choose_random_direction() -> None  # Random wander behavior
    draw(screen: pygame.Surface) -> None  # Render creature
    get_score_value() -> int  # Return score value
```

### Menu Contract (menu.py)
```python
class Menu:
    # Properties
    screen: pygame.Surface
    buttons: list[pygame.Surface]  # Main menu buttons
    selected_index: int  # Current selection
    font: pygame.font.Font
    small_font: pygame.font.Font
    
    # Dropdowns
    difficulty_dropdown: Dropdown
    resolution_dropdown: Dropdown
    spawn_rate_dropdown: Dropdown
    
    # Sounds
    hover_sound: pygame.mixer.Sound
    click_sound: pygame.mixer.Sound
    
    # Methods
    handle_input(event: pygame.Event) -> str  # Returns action string
    draw(state: GameState) -> None  # Render appropriate menu
```

### Sprite Generation Contract (sprites.py)
```python
# Terrain Sprites
create_tree_sprite() -> pygame.Surface  # TREE_SIZE = (80, 100)
create_boulder_sprite() -> pygame.Surface  # BOULDER_SIZE = (60, 50)
create_bridge_sprite() -> pygame.Surface  # BRIDGE_SIZE = (100, 60)
create_river_sprite(width: int, height: int) -> pygame.Surface
create_road_sprite(width: int, height: int) -> pygame.Surface

# Character Sprites
create_player_sprite() -> pygame.Surface  # PLAYER_SIZE = (40, 40)
create_creature_sprite(creature_type: str) -> pygame.Surface  # CREATURE_SIZE = (30, 30)

# UI Sprites
create_menu_button(text: str) -> pygame.Surface
create_option_button(text: str) -> pygame.Surface
create_notification_sprite(text: str) -> pygame.Surface

# Creature Types
CREATURE_TYPES = [
    "unicorn", "dragon", "fairy", 
    "goblin", "pegasus", "griffin", 
    "kraken", "phoenix", "minotaur"
]
```

### Configuration Contract (config.py)
```python
# Screen Settings
SCREEN_WIDTH: int = 800
SCREEN_HEIGHT: int = 600
AVAILABLE_RESOLUTIONS: list[tuple[int, int]]
FPS: int = 60

# Colors (RGB tuples)
SKY_BLUE: tuple = (135, 206, 235)
FOREST_GREEN: tuple = (34, 139, 34)

# Gameplay Settings
PLAYER_SPEED: int = 4
DEFAULT_CREATURE_COUNT: int = 10
DIFFICULTIES: list[str] = ['Easy', 'Normal', 'Hard']
CREATURE_SPAWN_RATES: list[str] = ['Slow', 'Normal', 'Fast']

# Key Bindings (string keys)
DEFAULT_KEY_BINDINGS: dict[str, str] = {
    'up': 'w', 'down': 's', 'left': 'a', 'right': 'd',
    'check': 'space', 'pause': 'escape'
}

# Sprite Sizes
PLAYER_SIZE: tuple[int, int] = (40, 40)
TREE_SIZE: tuple[int, int] = (80, 100)
BOULDER_SIZE: tuple[int, int] = (60, 50)

# Forest Settings
FOREST_WIDTH: int = 2000
FOREST_HEIGHT: int = 1500
MIN_OBJECT_SPACING: int = 150

# Creature Settings
CREATURE_SPEED: int = 2
MOVE_INTERVAL: int = 30
```

### Main Game Flow (Menu → Gameplay → Win)

```
┌─────────────────────────────────────────────────────────────────────┐
│                           GAME ENTRY POINT                          │
└─────────────────────────────────────────────────────────────────────┘
                                    │
                                    ▼
┌─────────────────────────────────────────────────────────────────────┐
│                    GameState.change_state("menu")                   │
└─────────────────────────────────────────────────────────────────────┘
                                    │
                                    ▼
┌─────────────────────────────────────────────────────────────────────┐
│                         Menu.draw("menu")                           │
│  - Main menu with: New Game, Options, Quit                          │
│  - Hover sound on mouse over                                        │
│  - Click sound on selection                                         │
└─────────────────────────────────────────────────────────────────────┘
                                    │
                    ┌───────────────┼───────────────┐
                    ▼               ▼               ▼
              [New Game]        [Options]         [Quit]
                    │               │               │
                    ▼               │               ▼
┌────────────────────────────────────────────────────────────────────┐
│                   Menu.handle_input()                              │
│                   Returns: "start_game"                            │
└────────────────────────────────────────────────────────────────────┘
                                    │
                                    ▼
┌─────────────────────────────────────────────────────────────────────┐
│                  GameState.change_state("playing")                  │
│                  Game initialization                                │
│  - Player spawns at center of forest (1000, 750)                   │
│  - Forest generated with trees, boulders, roads, rivers, bridges   │
│  - 10 creatures randomly placed in hiding spots                    │
│  - Whimsical theme music starts playing                            │
└─────────────────────────────────────────────────────────────────────┘
                                    │
                                    ▼
┌─────────────────────────────────────────────────────────────────────┐
│                         Game.run() Loop                             │
│  ┌───────────────────────────────────────────────────────────────┐  │
│  │                    _handle_input()                            │  │
│  │  - WASD/Arrow keys → Player.handle_input()                    │  │
│  │  - Space key → Check for creature in adjacent object          │  │
│  │  - ESC key → GameState.change_state("paused")                 │  │
│  └───────────────────────────────────────────────────────────────┘  │
│                                    │                                 │
│                                    ▼                                 │
│  ┌───────────────────────────────────────────────────────────────┐  │
│  │                      _update()                                │  │
│  │  - Player.update() → Move player rect                         │  │
│  │  - Creature AI: creature.update() → Random wander             │  │
│  │  - Check for creature discovery (Space + adjacent object)     │  │
│  │  - If found: play happy_alert, show "+1" notification         │  │
│  │  - Score tracking and win condition check                     │  │
│  └───────────────────────────────────────────────────────────────┘  │
│                                    │                                 │
│                                    ▼                                 │
│  ┌───────────────────────────────────────────────────────────────┐  │
│  │                       _draw()                                 │  │
│  │  - Fill background (SKY_BLUE)                                 │  │
│  │  - Draw terrain: trees, boulders, road, river, bridge        │  │
│  │  - Draw creatures                                             │  │
│  │  - Draw player with notifications                             │  │
│  │  - Draw score display                                         │  │
│  └───────────────────────────────────────────────────────────────┘  │
└─────────────────────────────────────────────────────────────────────┘
                                    │
                    ┌───────────────┼───────────────┐
                    ▼               ▼               ▼
              [Score = 10]    [ESC pressed]     [Game Over]
                    │               │               │
                    ▼               │               │
┌────────────────────────────────────────────────────────────────────┐
│                   Win Condition Met                                │
│  - Play fanfare sound (new audio generation)                       │
│  - Display "Congratulations! You found all creatures!"             │
│  - Show final score and restart options                            │
└────────────────────────────────────────────────────────────────────┘
                                    │
                                    ▼
┌─────────────────────────────────────────────────────────────────────┐
│                    Paused Menu State                                │
│  - Continue, Options, Exit buttons                                 │
│  - ESC returns to game                                             │
│  - Options opens configuration menu                                │
└─────────────────────────────────────────────────────────────────────┘

## 4. MICRO-PLANNING PROTOCOLS

### Tier 2 Micro Planner Requirements

#### Section A: Audio System Implementation
**Priority**: High | **Complexity**: Medium

1. **Audio Generation Subsystem**
   - Create `audio_generator.py` module for procedural sound generation
   - Implement `generate_melodic_sequence()` function for music loops
   - Implement `generate_sfx()` function for short effects
   - Ensure all audio is 60+ seconds for main themes

2. **Sound Management Contract**
   ```python
   class SoundManager:
       def __init__(self):
           self.mute: bool = False
           self.music_volume: float = 0.7
           self.sfx_volume: float = 0.5
       
       def play_music(theme_name: str) -> None
       def play_sfx(effect_name: str) -> None
       def set_music_volume(volume: float) -> None
       def set_sfx_volume(volume: float) -> None
   ```

3. **Testing Requirements**
   - Test audio generation with different parameters
   - Verify loop duration is 60+ seconds
   - Test volume control functionality

#### Section B: Sprite Animation System
**Priority**: High | **Complexity**: Medium-High

1. **Animation Subsystem**
   - Create `animation.py` module for sprite animation
   - Implement `SpriteAnimation` class with frame management
   - Support horizontal/vertical flip for direction changes

2. **Creature Animation States**
   ```python
   class CreatureAnimation:
       IDLE = "idle"
       WALK = "walk"
       FLEE = "flee"  # When discovered by player
       
       def get_frame(delta_time: float) -> pygame.Surface
       def play_flee_animation() -> None
   ```

3. **Player Animation States**
   - Idle (facing each direction)
   - Walk (facing each direction with frame cycling)

#### Section C: Forest Generation System
**Priority**: High | **Complexity**: Medium

1. **Map Generation Contract**
   ```python
   class ForestGenerator:
       def generate_forest(width: int, height: int) -> dict:
           return {
               'trees': [(sprite, (x, y)), ...],
               'boulders': [(sprite, (x, y)), ...],
               'road': {'y': int, 'sprite': Surface},
               'river': {'y': int, 'width': int, 'sprite': Surface},
               'bridge': {'rect': Rect, 'sprite': Surface}
           }
   ```

2. **Object Placement Rules**
   - Minimum spacing: 150 pixels between objects
   - Trees: Randomly distributed, avoid roads
   - Boulders: Clusters of 2-4, avoid player spawn area
   - Rivers: Horizontal or vertical, must cross forest
   - Bridges: Must span rivers at intersection points

3. **Creature Hiding Spots**
   - Inside trees (behind trunk)
   - Under boulders (partially visible)
   - Under bridges (hanging from structure)
   - In rivers (water creatures only)

#### Section D: Input Handling System
**Priority**: High | **Complexity**: Low

1. **Input Contract**
   ```python
   class InputManager:
       def __init__(self, key_bindings: dict):
           self.bindings = key_bindings  # {'up': 'w', ...}
       
       def is_action_pressed(action: str) -> bool
       def get_direction() -> tuple(int, int)
   ```

2. **Key Binding Configuration**
   - Support WASD and Arrow keys
   - Space for check action
   - ESC for pause menu

#### Section E: Menu System Implementation
**Priority**: High | **Complexity**: Medium

1. **Options Menu Contract**
   ```python
   class OptionsMenu:
       def __init__(self, current_settings: dict):
           self.resolution_dropdown: Dropdown
           self.key_bindings: dict
           self.creature_count: int
           self.music_volume: float
           self.sfx_volume: float
       
       def update_setting(key: str, value) -> None
       def apply_settings() -> None
   ```

2. **Button Interaction Contract**
   - Hover state: Color change to GOLD
   - Click state: Play click sound
   - Mouse leave: Return to default color

#### Section F: Game State Management
**Priority**: High | **Complexity**: Low

1. **State Transition Rules**
   ```
   MENU → PLAYING (New Game)
   MENU → OPTIONS (Options selected)
   PLAYING → PAUSED (ESC pressed)
   PAUSED → PLAYING (Continue selected)
   PAUSED → OPTIONS (Options selected)
   PAUSED → MENU (Exit selected)
   PLAYING → GAME_OVER (Win condition met)
   ```

2. **State Persistence**
   - Save settings to config file
   - Restore previous state on resume

#### Section G: Testing Protocol
**Priority**: High | **Complexity**: Medium

1. **Edge Case Testing**
   - Player at forest boundaries
   - All 10 creatures found simultaneously
   - Rapid ESC key presses during gameplay
   - Volume control at minimum/maximum
   - Different resolutions and aspect ratios

2. **Error Handling Requirements**
   ```python
   try:
       # Game operations
   except pygame.error as e:
       log_error(f"Pygame error: {e}")
       show_error_dialog(str(e))
   except FileNotFoundError as e:
       log_error(f"File not found: {e}")
       use_default_assets()
   ```

3. **Logging System**
   - Log level: INFO, WARNING, ERROR
   - Log file: `logs/game_{timestamp}.log`
   - Console output for errors only

### Micro-Planning Deliverables

Each micro-planning session should produce:
1. Implementation plan with specific line numbers
2. Test cases for the feature
3. Integration points with existing modules
4. Known limitations and workarounds

### Code Quality Standards
- All functions must have docstrings
- Type hints required for all function signatures
- Error handling with try/except blocks
- Logging for all major operations
- No hardcoded values (use config.py constants)

<!-- FINAL SECTION COMPLETE -->