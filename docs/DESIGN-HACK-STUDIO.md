# Design: FE8 Hack Studio & Dual-Target Custom Campaign

A Git-friendly Fire Emblem 8 (US) ROM hack buildfile, shared-C custom mechanics library,
and local web-based **FE8 Hack Studio** designed to author a ~10-map original campaign
with custom portraits/sprites that runs identically:

1. **As a genuine GBA ROM hack** (`build/MyHack.gba` + `build/MyHack.bps`, playable in
   mGBA, embedded mGBA-WASM in the browser, Analogue Pocket, and real GBA hardware).
2. **Natively in `super-sacred-stones`** (`C:/progs/super-sacred-stones`), gaining 16:9
   widescreen, live unit side panel, touch/mouse R-info HelpBox, unified 8×8 GBA HUD
   map-battle banner, 60 fps GPU rendering, PS Vita support, and fast-forward E2E sweeps.

## Core Architecture

### 1. Source-of-Truth Project Format (`project/`)
All authored content lives as clean, diffable JSON + PNG assets in Git:
- `project/campaign.json`: campaign metadata, chapter order (`ch01`..`ch10`), global flags.
- `project/chapters/chNN.json`:
  - **Map grid:** width, height, tileset/palette IDs, 16-bit tile grid, tile-change rects.
  - **Multi-floor layout:** floor definitions & stair/switch links.
  - **Special tiles:** linked teleporter pairs `(x1,y1) <-> (x2,y2)`, destructible obstacles,
    pushable block tiles + pressure-plate flag targets.
  - **Units & Waves:** starting player/enemy/NPC units and reinforcement/ambush groups
    (supports enemy-less maps where enemies spawn only after triggers/interactions).
  - **Triggers:** `AREA` tile rects, `LOCA` switches/chests/villages, pressure-plate
    triggers, turn triggers, talk triggers, flag conditions.
  - **Cutscenes & Scripts:** ordered event timelines (dialogue with portrait/speaker slots,
    camera pans, unit moves, `LOAD1` spawns, choices, flags, BGM/SFX, custom `ASMC` calls).
  - **Metadata:** chapter name, objective text, BGM, fog, prep screen, victory condition.
- `project/units.json`, `project/items.json`, `project/text.json`, `project/assets/`:
  custom character/class/item definitions, dialogue text, and 16-color PNG portraits/sprites.

### 2. Dual-Target Buildfile & Shared-C Mechanics (`tools/build_rom.py`, `mechanics/`)
- Base ROM (never committed): `C:/progs/msys2/tmp/opencode/rom/Fire Emblem - The Sacred Stones (USA, Australia).gba`.
- `tools/build_rom.py` compiles `project/*.json` + `mechanics/*.c` into:
  - `build/MyHack.gba` (patched FE8 US ROM with repointed tables, compressed maps/portraits,
    compiled event bytecode, and Thumb-compiled `mechanics/*.c` hooks).
  - `build/MyHack.bps` (distributable patch).
  - `build/hooks.json` (manifest of custom hook addresses & metadata for `super-sacred-stones`).
- **Shared-C Custom Mechanics (`mechanics/`):**
  1. **Enemy-less maps with ambush spawns** (flag-gated victory + `AREA`/`LOCA` `LOAD1` waves).
  2. **Teleporters** (paired warp tiles/command with Warp flash/SFX).
  3. **Destructible & Pushable tiles** (attackable walls + "Push" unit action with
     passability check, block sprite/terrain update, and pressure-plate flag triggers).
  4. **Multi-floor maps** (clean floor-switching with camera pan & floor-aware unit visibility).
  5. **Inventory-gated retaliation** (`BattleInitTargetCanCounter` hook requiring a
     counter-eligible weapon kind in the defender's inventory).
  6. **Rankless new weapon type** (dedicated weapon type ID + 16×16 icon skipping
     weapon-rank checks and WExp gain).

#### Buildfile as implemented (HACK-01)

`python tools/build_rom.py [--base-rom PATH]` (or `FE8_US_ROM`) writes new data into the
unused ROM space at `0x08B2A610` and repoints `gChapterDataAssetTable` (map, map changes,
events) and `gMsgTable`. `python tools/test_rom.py` plays the result in libmgba and in the
`super-sacred-stones` headless engine.

#### Custom mechanics as implemented (HACK-02)

Every build compiles `mechanics/*.c` to ARM7TDMI Thumb (`arm-vita-eabi-` or
`arm-none-eabi-` GCC, or `ARM_PREFIX`), places it in free space and hooks it in.
`hooks.json` lists the hooks (`custom_hooks`) and settings (`mechanics`). The same
files compile as plain C99; a native engine calls the `Mech_*` rules in
`mechanics.h` and supplies its own unit, item and map lookups. Without settings the
game plays as vanilla. `python tools/test_mechanics.py` tests host, Thumb and mGBA.

`campaign.json`:

```json
"mechanics": {
  "counterRule": { "types": ["sword"], "items": ["iron_lance"] },
  "ranklessWeapon": { "items": ["iron_lance"], "name": "Arcane" }
}
```

`types` are `sword lance axe bow anima light dark monster rankless`. Rankless items
must be unlocked vanilla weapons; `icon` (16 rows of 16 hex palette digits)
replaces the built-in icon.

Map documents (floor 0 only): `teleporters` (`{a, b}`), `pushBlocks`
(`{x, y, tile?}`), `floorTile` (left behind by a block; default the commonest tile),
`plates` (`{x, y, flag, script?, doneFlag?}`) and `destructibles`
(`{x, y, tile?, rubble?, hp?}`, one wall HP per chapter, snags always 20). Units get
"Portal" on a teleporter and "Push N/E/S/W" beside a block. Scripts may use
`{"teleport": true}` to warp the active unit.

Terrain and tileset edits (STUDIO-03B):
- `projects/<slug>/terrains.json` holds only differences from vanilla (`0x00..0x40`) plus
  net-new terrains (`0x41..0x7F`). `projects/<slug>/tilesets/<id>.json` holds metatile ->
  terrain assignments (shared by tilesets with the same config asset) and custom brushes.
- Vanilla stat/cost edits are written in place; renames use spare message ids. Cost groups
  apply to all weathers: Foot (recruit, lord, fighter, brigand, thief, civilian tables),
  Knight (armor), Cavalry (horses, beasts), Flier, Pirate/Water (pirate, berserker), Mage.
  Def/Avo/Res apply to ground units; fliers stay at 0.
- A net-new terrain moves every terrain-indexed table to free space (extended), and raises
  the bound of the four move-cost copy loops. This is the only game code patched.
- `super-sacred-stones` compiles the class terrain tables in, so it sees tileset terrain
  assignments but not stat/cost edits, and does not support net-new terrain ids.

Project format (`"format": 1`):
- `chapters/chNN.json`: `rom_chapter` (FE8 chapter slot; `ch01` uses slot 0 so New Game
  starts on it), `metadata` (text keys), `map` (`tileset` IDs, a `legend` of 16-bit tile
  values and character `rows`), `flags` (8..39), `units.player`, `waves`, `triggers`
  (`area` with `rect`, or `switch` with `x`,`y` on a house/village tile), `victory`
  (`defeat_all` gated on a flag) and `scripts` (`load`, `say`, `camera`, `sleep`,
  `set_flag`, `return_to_title`).
- `units.json` / `items.json`: unit templates (character, class, level, items, AI,
  portrait) and item keys to FE8 item IDs.
- `text.json`: `strings` and `dialogue`, each with the FE8 message ID it replaces.

Studio map documents (`projects/<slug>/maps/<id>.json`) hold floor 0 as `width`, `height`,
`legend`, `rows`, plus `name`, `tileset`, `floorName`, extra `floors`, `teleporters`
(`{a, b}` of `{floor, x, y}`) and `pushBlocks`; the build compiles floor 0 only until
HACK-02. Units, waves, triggers, flags and scripts are saved in the chapter that uses the
map (in the map document itself while no chapter does). The Map Editor's terrain brushes
are 16-entry N/E/S/W tables learned from the vanilla maps that share the tileset
(`GET /api/tilesets/{id}/brushes`), resolved by `studio/src/autotile.ts`.

Constraints found while building the slice:
- `super-sacred-stones` compiles the US chapter table into the binary, so a chapter keeps
  its slot's tileset and title/objective message IDs.
- The engine accepts only the clean ROM; set `FE8_DEV_SKIP_ROM_CHECK=1` to run `MyHack.gba`.
- The engine queues every matching event before running any, so the Defeat-All script
  checks both the ambush flag and the live enemy count.
- The chapter title card and save-menu label are images and still read
  "Prologue: The Fall of Renais".

#### RPGScript as implemented (STUDIO-04)

`tools/rpgscript_fe8.py` parses, lints and compiles `projects/<slug>/scripts/*.rpgscript`; the
server's lint and the build run the same compiler.

- `<chapter id>.rpgscript` (or the file a chapter names in `"rpgscript"`) belongs to that
  chapter. Other files hold `@helper` scripts, which `+:helper()` inlines.
- A script named like a chapter JSON script (`#load@` is `opening`) replaces it; the victory
  guard stays in front of a scripted victory.
- `#area@n(x1,y1,x2,y2[,flag])`, `#action@n(x,y[,flag])` and `#turn@n(turn[,phase])` add
  triggers. Without arguments a header only supplies the body for the chapter's own trigger.
  `@this` under a header keeps `rpgscript-vs` linting the body.
- `+showChoice([speaker,] "Prompt", "Label", target, ...)`: a target is a helper, `flag:name`,
  `global:name` or `none`. FE8 text only has a Yes/No prompt, so labels other than Yes/No are
  asked one at a time as "Label?"; cancel or skip picks the last option.
- Consecutive dialogue lines are one message with up to two faces on screen. Emotes are
  `smile`, `closed`, `half`, `wink`. Dialogue takes message ids `0x910..0xAFF`.
- Unknown `?once`/`?is`/`+setFlag` flags get a free chapter flag (8..39) with a warning; global
  flags are `0x65+`, from `campaign.json` `flags` or allocated in campaign order.
- The game's text tree cannot encode some rare capitals next to certain letters (e.g. "Ok");
  the linter reports it.
- `python tools/rpgscript_fe8.py --catalog` regenerates `tools/fe8-scene-commands.ts`, used by
  `.vscode/settings.json`.

### 3. Web-Based FE8 Hack Studio (`studio/` + `server/`)
- **Backend (`server/app.py`):** Minimal Python standard-library `http.server` (`ThreadingHTTPServer`, no Flask/FastAPI) handling project JSON CRUD, FE8 tileset PNG extraction, incremental builds, and native engine launch.
- **Frontend (`studio/`, Vite + TypeScript — zero React, minimal dependencies):**
  - Custom Fire Emblem-ified NES.css component library (`studio/src/ui/fe-ui.css` + `studio/src/ui/components.ts`), flat solid FE8 palette (no gradients), Sacred Stones speech-bubble dialogue preview, and solid slate-blue (`#587094`) FE8 ornate modal windows.
  - **UI Rules (Modals):**
    - All confirm modals MUST order buttons **`OKAY` then `CANCEL`** and right-justify them (use `showConfirmModal()`).
    - Modals MUST NOT close on backdrop click; close only via explicit action buttons or `Escape`.
  - **Ephemeral Virtual Folder Explorer (`feAssetTree()`):** VS Code-style nested folder tree (drag-and-drop, inline rename, `+ Folder`, search) stored in project metadata for all asset pickers (Maps, Cutscenes, Items, Characters, Portraits, Sprites, Tilesets) — decoupled from GBA ROM IDs.
  - **Icons & Real In-Game Asset Previews:**
    - Studio chrome/toolbars/folder tree use self-hosted **game-icons.net** SVGs (`studio/src/ui/game-icons/`, CC BY 3.0).
    - **Game Asset Preview Rule:** Anywhere the Studio references a game asset (units on the map & in the Units Inspector, portraits in Cutscenes, weapon/item/affinity icons in the Item Editor & HelpBoxes, tiles in the Map Canvas & Palette), it MUST render the **actual pixel-art sprite/portrait/icon/tile** extracted on demand from the local FE8 US base ROM (or the project's custom PNG override) with `image-rendering: pixelated` — never text abbreviations or placeholder boxes:
      - `/api/tilesets/{id}.png` (tileset sheets + terrain metadata)
      - `/api/sprites/map/{id}.png?faction=player|enemy|npc` (standing map sprites in authentic faction palettes)
      - `/api/portraits/{id}.png` (80×72 mugs & 32×32 mini-mugs)
      - `/api/icons/item/{id}.png` & `/api/icons/affinity/{id}.png` (16×16 item & affinity icons)
  - **Chapters vs. Maps:** Maps own grid/width/height/tileset/floors (edited in `Map Editor → Meta`); Chapters live in a dedicated **`Campaign / Chapters`** app referencing a map from the Virtual Folder Tree and owning campaign order, next-chapter flow, title/objective, BGM, fog, prep screen, victory condition, and chapter scripts.
    - Supports **Cutscene-Only Chapters** (no map required; runs an opening script and transitions via `NEXT_CHAPTER` with optional native FE8 Save Screen — ideal for pre-chapter intros and config modals before Chapter 1).
    - Supports **`CHOICE / CONFIG MODAL`** script steps (prompt + 2–4 options binding player selections directly to Global/Permanent Flags `0x65+` or branching to sub-scripts).
  - **Terrain Auto-Tile Brushes & `Terrains & Tilesets` App:**
    - Define 11-tile / 16-tile cardinal bitmask terrain brushes (Roads, Rivers, Forests, Cliffs, Walls) per tileset so painting with the Brush tool automatically resolves corners, edges, and junctions (with a toggle back to Raw Tile mode for accent tiles).
    - Dedicated **`Terrains & Tilesets`** base-asset app: inspect/paint metatile → Terrain ID assignments on any tileset (with zoom/grid/terrain overlay), edit custom auto-tile brushes per tileset, edit per-terrain Name, Def/Avo/Res bonuses, and per-class Movement Cost tables, and create net-new Terrain IDs (`0x41+` for Conveyors, Teleporters, Pushable Blocks, Pressure Plates) compiled cleanly into `build/MyHack.gba`.
  - **Multi-Project + Base-ROM Overlay & Persistent State:** Switch between projects (`projects/<slug>/`) layered as diffs/additions over the read-only vanilla FE8 US ROM catalog, and persist active project, active app, open chapter/floor, zoom/pan, and tool state across reloads.
  - 2D Map Canvas rendering real FE8 tilesets extracted from the base ROM (brush, fill,
    rect, eyedropper, terrain overlay, tile changes, multi-floor tabs, linked teleporters,
    destructible & pushable blocks).
  - Units & Triggers Inspector (visual drag-and-drop placement & trigger-to-script linking).
  - **Cutscene & Script Editor (RPGScript + CodeMirror 6):**
    - Scenes are stored on disk as plain `.rpgscript` files (`projects/<slug>/scripts/*.rpgscript`) using the FE8-targeted subset of `incanterm`'s `rpgscript` language (`#load@`, `#area@`, `#action@`, `#turn@`, `@helper`, `Speaker&emote: "Text"`, `+command(...)`, `+?once(flag):{...}`, `+?is(flag):{...}`, `+?else:{...}`, `+:helper()`), compiled 1:1 to FE8 event bytecode + text entries by `tools/build_rom.py`.
    - In-browser code editor uses **CodeMirror 6** (the one permitted UI/editor dependency alongside Vite + TypeScript) with RPGScript syntax highlighting, inline red/yellow lint squiggles, hover docs, and autocomplete for commands, units, waves, flags, portraits, and BGM — plus a live Sacred Stones speech-bubble stage preview synced to the cursor line.
    - Generates an `fe8-scene-commands.ts` catalog compatible with the user's `rpgscript-vs` extension so `.rpgscript` files also have full LSP support in Cursor / VS Code.
  - Map Metadata Panel & Custom Portrait/Sprite Importer (auto-quantize to 16-color FE8 PNGs).
  - **1-Click "Test in Browser" (mGBA-WASM):** calls `POST /api/build?chapter=chNN` (~1–2s
    incremental build with chapter-jump boot option) and boots `MyHack.gba` directly inside
    an embedded mGBA-WASM canvas in the browser.
  - **1-Click "Test in Native Engine":** launches the freshly built `MyHack.gba` in
    `C:/progs/super-sacred-stones` for widescreen, touch/mouse, and E2E verification.

### 4. Compile-Time QoL & UI Feature Toggles (`campaign.json` → `features`)
Future hacks can opt into GBA ROM-level QoL and UI patches at compile time via a `features`
object in `campaign.json` (toggled in the Studio's **Campaign / Build Settings** panel). All
toggles default to `false` so baseline hacks stay vanilla, while enabled features compile
directly into both `MyHack.gba` and `MyHack.bps`:

- **Tier 1 (Small ROM / Thumb Patches):**
  - `defaultFastConfig`: New Game defaults to Text Speed = Max, Game Speed = Fast, and/or Combat Animations = Off (`InitPlayConfig` patch).
  - `stationaryMapBattleBanner`: Unified 8×8 GBA HUD map-battle banner (when animations are off) that stays stationary instead of sliding or flipping.
  - `uiPolish`: Eliminate stat-screen black flash, soften combat hit flash, and fix cancel SFX priority.
  - `crashGuards`: Bounds-check vanilla map/AI unit loops (`RefreshUnitsOnBmMap`, `AiGetFriendZoneCombatScoreComponent`, etc.) for safer custom maps.
- **Tier 2 (C / Thumb Hooks in `mechanics/`):**
  - `dangerZone`: Awakening/Conquest-style toggleable enemy attack-range overlay on the map (e.g. `Select`), auto-hidden over menus, trade, and battle forecast.
  - `supportHearts`: Subtle floating pink support heart OAM sprite over adjacent units when they gain support points on Turn 2+.
  - `enemyPhaseSkip`: `Start` skips the current enemy-phase battle or fast-skips Enemy/NPC phase animations/delays, stopping immediately on Player Phase, blue unit death, dialogue, or events.
  - `mapHpBars`: Tiny OAM HP bars and drop/talk/warning icons rendered on map sprites.
  - `growthDisplay`: Press `Select` on the Stat Screen to toggle stat values ↔ color-coded growth rates (%).

*(Native-only features — 16:9 widescreen, docked live unit side panel, touch/mouse R-info
HelpBox, host fast-forward, save states, and 60 fps GPU rendering — remain in
`super-sacred-stones`.)*

## OMCL Task Breakdown

| ID | Summary |
| --- | --- |
| `HACK-01` | Buildfile toolchain (`tools/build_rom.py`), clean FE8 US ROM patcher, and 1-map vertical slice (ambush spawn) verified in mGBA & `super-sacred-stones`. |
| `HACK-02` | Shared-C custom mechanics (`mechanics/`): inventory-gated retaliation, rankless weapon type, teleporters, destructible/pushable tiles, multi-floor maps (GBA + native engine). |
| `HACK-03` | Web Hack Studio core (`studio/` + `server/`): real FE8 tileset extractor, 2D map editor (multi-floor, teleporters, blocks), unit/wave placement, and map metadata panel. |
| `HACK-04` | Web Hack Studio: visual Trigger Editor (`AREA`, `LOCA`, pressure plates, turn/talk) and structured Cutscene & Script Editor with live portrait previews & event compiler. |
| `HACK-05` | 1-click incremental build + embedded **mGBA-WASM** "Test in Browser" (auto-booting active chapter) + "Test in Native Engine" launcher. |
| `HACK-06` | Custom Portrait & Sprite Importer, 10-chapter campaign scaffold (`ch01`–`ch10`), 2-chapter playable showcase exercising all custom mechanics, and E2E sweep integration. |
| `HACK-07` | Compile-time QoL/UI feature-toggle framework (`campaign.json` `features` + Studio Campaign Settings UI) and Tier 1 ROM patches (`defaultFastConfig`, `stationaryMapBattleBanner`, `uiPolish`, `crashGuards`). |
| `HACK-08` | Tier 2 compile-time GBA UI/QoL hooks (`dangerZone`, `supportHearts`, `enemyPhaseSkip`, `mapHpBars`, `growthDisplay`). |
| `HACK-09` | Battle Animation Aseprite Pipeline: export vanilla battle animations to spritesheet PNG + `anim.json` (modes, durations, strike/hit frame, SFX), edit in Aseprite & Ctrl+S, auto-slice OAM/256×64 4bpp sheets + compile FE8 `Banim` scripts & 4-faction palettes into `MyHack.gba`, plus add new animations. |
| `HACK-10` | Spell & Map Effects Aseprite Pipeline: export & re-import spell/skill/map effect spritesheets + `effect.json` (frame timing, blend mode, SFX, hit frame) compiled into `MyHack.gba`. |
