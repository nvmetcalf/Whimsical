# Whimsical Forest - Implementation Plan

## Phase 1: Core Architecture Scaffolding (Current Pass)

### Module Files to Stage:
- [x] `main.py` - Root package router entry point
- [x] `src/config.py` - Global constants and configuration  
- [x] `src/game_state.py` - State machine management
- [x] `src/menu.py` - UI menu system with dropdowns and button handling
- [x] `src/player.py` - Player movement, input handling, notifications
- [x] `src/creature.py` - Creature spawning, AI movement, scoring
- [x] `src/sprites.py` - Sprite generation functions for all game objects

### Audio Assets to Generate:
- [ ] Task: assets/audio/music_main_theme.wav - STYLE: "8-bit chiptune cheerful retro forest melody, instrumental, pure music, 120bpm" - DURATION: 65
- [ ] Task: assets/audio/music_gameplay_loop.wav - STYLE: "retro ambient exploration theme, gentle piano and synth pads, instrumental, pure music, 90bpm" - DURATION: 70
- [ ] Task: assets/audio/sfx_button_hover.wav - PROMPT: "short high-pitched retro UI hover blip sound effect" - DURATION: 1
- [ ] Task: assets/audio/sfx_button_click.wav - PROMPT: "retro arcade button press click with satisfying mechanical snap" - DURATION: 1

### Image Assets to Generate:
- [ ] Task: assets/images/hero_spritesheet.png - PROMPT: "2D retro pixel art forest explorer character sprite sheet, vibrant colors, standing pose facing all four directions" - LAYOUT: "64x64, 4 rows, idle_up:1, idle_down:1, idle_left:1, idle_right:1"
- [ ] Task: assets/images/creature_spritesheet.png - PROMPT: "2D retro pixel art whimsical forest creature sprite sheet with various animal types (rabbit, fox, bird), cute expressions" - LAYOUT: "48x48, 3 rows, rabbit_idle:4, fox_idle:4, bird_fly:6"
- [ ] Task: assets/images/terrain_spritesheet.png - PROMPT: "2D retro pixel art forest terrain sprites including trees with foliage, boulders, river water tiles, wooden bridge segments" - LAYOUT: "32x32, 5 rows, tree_trunk:1, leaves_top:1, rock_boulder:1, water_shallow:1, wood_bridge:1"
- [ ] Task: assets/images/ui_menu_buttons.png - PROMPT: "2D retro pixel art UI button sprites for main menu including start game, options, exit buttons with gold hover state highlight" - LAYOUT: "160x48, 3 rows, btn_start:normal, btn_options:normal, btn_exit:normal"
- [ ] Task: assets/images/ui_notifications.png - PROMPT: "2D retro pixel art floating notification sprites showing +1 score popups and message bubbles with drop shadow effect" - LAYOUT: "32x32, 2 rows, plus_one:4, msg_bubble:6"

---

## Phase 2: Implementation Tasks (Tier 3)

### config.py
- [ ] Task: src/config.py - Define all screen constants (800x600 resolution), FPS settings, player speed=4, creature count=10, key bindings for WASD/Arrows + Space+ESC, and 20 named color RGB tuples

### game_state.py  
- [ ] Task: src/game_state.py - Implement GameState class with MENU/PLAYING/PAUSED/OPTIONS/GAME_OVER states, change_state(), resume_previous_state() methods, state query helpers (is_playing/is_menu/is_paused/is_options/is_game_over)

### menu.py
- [ ] Task: src/menu.py - Build MenuSystem class with dropdown components for resolution and creature count settings, button interaction handlers with hover/click states using GOLD color highlight

### player.py
- [ ] Task: src/player.py - Create Player class with sprite/rect/speed/direction properties, handle_input() method for WASD/Arrow keys, update() to move rect position, add_notification() and update_notifications() methods

### creature.py
- [ ] Task: src/creature.py - Implement CreatureManager class with spawn_creature(), ai_movement() using simple pathfinding toward player, collision detection against trees/boulders/rivers, scoring system tracking found creatures

### sprites.py
- [ ] Task: src/sprites.py - Create sprite generation functions: create_tree_sprite(), create_road_sprite(), create_river_sprite(), create_bridge_sprite(), create_boulder_sprite() for terrain; create_player_sprite(), create_creature_sprite(creature_type) for characters; create_menu_button(), create_option_button(), create_notification_sprite() for UI

### main.py
- [ ] Task: src/app_core.py - Implement game loop orchestrator with audio generation using Pygame Sound array-based system, state machine integration, and runtime entry point logic (this file will be referenced by root main.py)

---

## Phase 3: Integration & Testing

- [ ] Verify all imports resolve correctly between modules
- [ ] Test state transitions work properly (MENU→PLAYING→PAUSED→OPTIONS)
- [ ] Validate sprite generation produces valid Pygame Surfaces
- [ ] Confirm audio system generates playable sounds within duration constraints