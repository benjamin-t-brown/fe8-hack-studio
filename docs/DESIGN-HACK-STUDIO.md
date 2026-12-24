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
events) and `gMsgTable`. No game code is patched yet, so `hooks.json` has an empty
`custom_hooks` list. `python tools/test_rom.py` plays the result in libmgba and in the
`super-sacred-stones` headless engine.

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

Constraints found while building the slice:
- `super-sacred-stones` compiles the US chapter table into the binary, so a chapter keeps
  its slot's tileset and title/objective message IDs.
- The engine accepts only the clean ROM; set `FE8_DEV_SKIP_ROM_CHECK=1` to run `MyHack.gba`.
- The engine queues every matching event before running any, so the Defeat-All script
  checks both the ambush flag and the live enemy count.
- The chapter title card and save-menu label are images and still read
  "Prologue: The Fall of Renais".

### 3. Web-Based FE8 Hack Studio (`studio/` + `server/`)
- **Frontend (`studio/`, Vite + React + TypeScript):**
  - 2D Map Canvas rendering real FE8 tilesets extracted from the base ROM (brush, fill,
    rect, eyedropper, terrain overlay, tile changes, multi-floor tabs, linked teleporters,
    destructible & pushable blocks).
  - Units & Triggers Inspector (visual drag-and-drop placement & trigger-to-script linking).
  - Structured Cutscene & Script Editor (dialogue with live portrait preview, moves,
    camera, spawns, choices, flags, live event preview & validation).
  - Map Metadata Panel & Custom Portrait/Sprite Importer (auto-quantize to 16-color FE8 PNGs).
  - **1-Click "Test in Browser" (mGBA-WASM):** calls `POST /api/build?chapter=chNN` (~1–2s
    incremental build with chapter-jump boot option) and boots `MyHack.gba` directly inside
    an embedded mGBA-WASM canvas in the browser.
  - **1-Click "Test in Native Engine":** launches the freshly built `MyHack.gba` in
    `C:/progs/super-sacred-stones` for widescreen, touch/mouse, and E2E verification.

## OMCL Task Breakdown

| ID | Summary |
| --- | --- |
| `HACK-01` | Buildfile toolchain (`tools/build_rom.py`), clean FE8 US ROM patcher, and 1-map vertical slice (ambush spawn) verified in mGBA & `super-sacred-stones`. |
| `HACK-02` | Shared-C custom mechanics (`mechanics/`): inventory-gated retaliation, rankless weapon type, teleporters, destructible/pushable tiles, multi-floor maps (GBA + native engine). |
| `HACK-03` | Web Hack Studio core (`studio/` + `server/`): real FE8 tileset extractor, 2D map editor (multi-floor, teleporters, blocks), unit/wave placement, and map metadata panel. |
| `HACK-04` | Web Hack Studio: visual Trigger Editor (`AREA`, `LOCA`, pressure plates, turn/talk) and structured Cutscene & Script Editor with live portrait previews & event compiler. |
| `HACK-05` | 1-click incremental build + embedded **mGBA-WASM** "Test in Browser" (auto-booting active chapter) + "Test in Native Engine" launcher. |
| `HACK-06` | Custom Portrait & Sprite Importer, 10-chapter campaign scaffold (`ch01`–`ch10`), 2-chapter playable showcase exercising all custom mechanics, and E2E sweep integration. |
