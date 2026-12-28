# FE8 Hack Studio

A local web studio for authoring a Fire Emblem: The Sacred Stones (US) ROM hack that runs as
a GBA ROM and natively in `super-sacred-stones`. Design: [docs/DESIGN-HACK-STUDIO.md](docs/DESIGN-HACK-STUDIO.md).

## Requirements

- Python 3.10+ and Node.js 20+.
- An ARM GCC to build ROMs (`mechanics/*.c` is compiled on every build): vitasdk at
  `C:/progs/vitasdk`, `arm-none-eabi-gcc` on `PATH`, or set `ARM_PREFIX`.
- A clean FE8 US ROM (never committed). Set `FE8_US_ROM` if it is not at
  `C:/progs/msys2/tmp/opencode/rom/`.
- For "Test in Native Engine": `super-sacred-stones` built for the US ROM (`-DFE8_REGION=us`)
  (`C:/progs/super-sacred-stones/build-windows/fe8.exe`, or set `FE8_NATIVE_EXE`).

## Start the Studio

```sh
python tools/run_studio.py
```

This starts the API server (port 8765) and the frontend (http://localhost:5173/), runs
`npm install` in `studio/` if needed and opens a browser. Ctrl+C stops both.
Options: `--port`, `--api-port`, `--no-open`.

## Playtesting

Both buttons save pending edits, then build `projects/<slug>/build/MyHack.gba` for the chapter
you are working on.

- **Test in Browser** boots the ROM in an embedded mGBA-WASM player (served locally; it needs
  WebGL 2 and the cross-origin isolation headers the Studio's Vite server sends).
  Keys: arrows, X = A, Z = B, A = L, S = R, Enter = Start, Backspace = Select; gamepads work.
  The player presses through the title and intro for you and lands in the chosen chapter.
- **Test in Native Engine** launches `fe8.exe --skip-intro` with its own save,
  `projects/<slug>/build/native-test.sav`. Pick New Game to start. It can jump to chapters in
  ROM slots 0 and 1 only; for later slots New Game starts at the beginning.

The quick boot is a playtest patch in `MyHack.gba` only; `MyHack.bps` never contains it. It
starts from a fresh party, so a chapter's opening must load its own units. For slots 2 and
up, the chapter runs in slot 1 of the browser playtest ROM.

## Battle animations

In the Class Editor, use **Export / Edit Attack** or **Export / Edit Crit** (edit a vanilla
animation) or **New Battle Anim** (copy it under a new id and assign it to the class).
They write `projects/<slug>/battle_anims/<id>/`:

- One PNG per mode (`melee_attack.png`, `melee_crit.png`, `stand.png`, `dodge.png`, ...,
  plus `*_back.png` when something is drawn in it): indexed 16-colour grid of frames
  (248x160 unless the art is larger). Keep it indexed in Aseprite. Add rows or columns to add
  frames. Each mode is edited on its own; redrawing `stand.png` does not change the
  standing pose inside the attack sheets.
- `palette.pal`: 4 factions x 16 colours. Colours edited in a PNG replace the player row for
  the whole animation.
- `anim.json`: per-mode steps (`frame`, `duration`, `strike` for the C01 hitstop, and FE8
  commands). `frame` numbers the cells of that mode's PNG, left to right, top to bottom.

Animations exported earlier with a single `sheet.png` shared by all modes still build.

`melee_attack_back` and `melee_crit_back` are the layers drawn alongside the attacker.
Edit timing in `melee_attack` / `melee_crit` only: once you do, the back layer takes its
durations, frame count, strike and commands from the front one and keeps just its own
`frame` numbers. Changing timing in a `_back` mode alone is a build error.

Save, then build: every folder there is compiled into `MyHack.gba` and `MyHack.bps`.
Named characters with their own battle palette still use it, by colour index.

## Spell and map effects in Aseprite

**Portraits & Sprites → Effects** exports a vanilla effect or creates a custom copy of one in
`projects/<slug>/effects/<id>/`:

- `sheet.png`: indexed 16-colour frame grid (colour 0 is transparent).
- `palette.pal`: used only if the sheet is saved without an indexed palette.
- `effect.json`: `target`, `frameCount`, `sequences` (`frame`/`duration` in 1/60 s ticks),
  `hitFrame` + `hitDelay` (impact), `blend` (`alpha`, `additive`, `opaque`) and `sfx`
  (song ids 1..255, `null` for silence).

| Template | Plays for | Frames | Limits |
|---|---|---|---|
| `warp` | event warps and the Portal command | 32x56, sequences `out` and `in` | 16 frames, 128 unique tiles, even durations |
| `fire` | Fire and Elfire battle background | 240x160: all `near` frames, then all `far` frames | 32 frames, 256 unique tiles |
| `fire-hit` | Fire hit flash (not Elfire), sequence `hit` | 240x160 | 32 frames, 256 unique tiles per frame, 31 ticks |

For `fire`, the `cast` durations must add up to at least 3 ticks less than the impact tick
(the durations of the first `hitFrame` steps plus `hitDelay`): the hit background reuses the
cast background's tiles and palette. `sfx.hit` is Fire's hit sound and `sfx.hitElfire` is
Elfire's. `fire-hit` has no `hitFrame`, `hitDelay` or `sfx`; it starts at the impact.

An effect is compiled into the game only when it has a `target` (the vanilla effect it
replaces); one effect per target. New custom effects start as drafts. These three templates
are the only engine slots: a custom effect takes one over, it does not add a new spell.

## Command line

```sh
python tools/build_rom.py [--project projects/<slug>] [--chapter ch01]
python server/test_server.py
python tools/test_rom.py
python tools/test_banim.py   # live battle with a customized animation
python tools/test_effects.py # live warp, Fire and Fire hit with customized effects
npm --prefix studio run build
```

The mGBA-WASM files come from the `@thenick775/mgba-wasm` npm package (MPL-2.0).
