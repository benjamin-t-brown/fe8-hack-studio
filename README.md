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

## Command line

```sh
python tools/build_rom.py [--project projects/<slug>] [--chapter ch01]
python server/test_server.py
python tools/test_rom.py
npm --prefix studio run build
```

The mGBA-WASM files come from the `@thenick775/mgba-wasm` npm package (MPL-2.0).
