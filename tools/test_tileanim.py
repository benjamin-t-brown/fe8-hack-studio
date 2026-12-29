#!/usr/bin/env python3
"""Animated map tiles: python tools/test_tileanim.py

1. Every vanilla objAnimId, exported in every tileset that uses it, compiles back
   byte for byte (tile strips and durations).
2. The starter map with customized animated tiles (painted pixels, a new frame
   count, custom durations) is built twice, replacing the vanilla animation and
   assigned to the tileset (new asset id in a relocated table). In mGBA the
   painted tiles must reach BG VRAM, cycle with exactly those durations and show
   on screen; the BPS patch must reproduce the ROM.
Needs the same tools as tools/test_rom.py (FE8_US_ROM, MSYS2_BIN).
"""
import json
import os
import shutil
import struct
import sys
import time

import test_mechanics
import test_rom
from test_rom import A, MAP_SIZE, START, check, passed

import build_rom
import fe8_banim
import fe8_gfx
import fe8_tileanim

WORK = test_rom.ROOT / "build" / "test" / "tileanim"
VRAM = 0x06000000 + 0x8000 + fe8_tileanim.FIRST_TILE * 32  # BG_TILE_ADDR(0x140)
TILESET = 1  # of the starter chapter (ROM slot 0, objAnimId 5)
DURATIONS = [10, 23, 45]
MAGENTA = 0x7C1F


class Alloc:
    """The part of build_rom.Rom that compile_table needs."""

    def __init__(self):
        self.blobs = {}

    def alloc(self, blob):
        address = 0x09000000 + sum((len(b) + 3) & ~3 for b in self.blobs.values())
        self.blobs[address] = bytes(blob)
        return address


def test_round_trip(data):
    exported = 0
    for tileset in fe8_tileanim.tilesets(data):
        palette = fe8_tileanim.tileset_palette(data, tileset)
        for anim in fe8_tileanim.tileset_anim_ids(data, tileset["id"]):
            directory = WORK / "vanilla" / f"{tileset['id']}-{anim}"
            frames = fe8_tileanim.vanilla_frames(data, anim)
            bank = fe8_tileanim.default_bank(data, tileset, len(frames[0][1]) // 32)
            fe8_tileanim.create(directory, frames, name="x", source=anim, tileset_id=tileset["id"],
                                palette160=palette, bank=bank)
            png = (directory / "sheet.png").read_bytes()
            check(png[25] == 3 and b"PLTE" in png and b"tRNS" in png, "sheet.png is not an indexed PNG")
            check(len(fe8_banim._indexed_pixels(png)[3]) == 16, "sheet.png must have 16 colours")
            rom = Alloc()
            table = rom.blobs[fe8_tileanim.compile_table(rom, fe8_tileanim.load(directory)[1])]
            start = struct.unpack_from("<I", data, fe8_tileanim.ASSET_TABLE + 4 * anim)[0] - 0x08000000
            check(len(table) == (len(frames) + 1) * 8 and table[-8:] == bytes(8), "bad frame table")
            for n in range(len(frames)):
                duration, size, pointer = struct.unpack_from("<HHI", table, 8 * n)
                vduration, vsize, vpointer = struct.unpack_from("<HHI", data, start + 8 * n)
                expected_size = len(frames[n][1])
                check(duration == vduration and size == expected_size and size <= vsize,
                      f"anim {anim} frame {n}: timing or size differs")
                check(rom.blobs[pointer] == data[vpointer - 0x08000000:vpointer - 0x08000000 + size],
                      f"anim {anim} frame {n}: tiles differ")
            if anim in (28, 125):
                check(all(len(gfx) == 0x400 for _, gfx in frames),
                      f"anim {anim}: expected overlapping 0x800 frames trimmed to 0x400 stride")
            exported += 1
    check(sorted(fe8_tileanim.vanilla_anim_ids(data)) and exported >= 5, "no animations exported")
    passed(f"{exported} vanilla tileset animations round-trip pixel-exact")


def make_project(data, target):
    test_mechanics.WORK = WORK
    project = test_mechanics.make_project()
    tileset = fe8_tileanim.tileset(data, TILESET)
    palette = fe8_tileanim.tileset_palette(data, tileset)
    for bank in range(10):
        palette[bank * 16 + 15] = MAGENTA
    (project / "tilesets").mkdir(exist_ok=True)
    (project / "tilesets" / f"{TILESET}.json").write_text(json.dumps(
        {"format": 1, "tileset": TILESET, "config": tileset["config"], "terrain": {}, "brushes": [],
         "palette": palette, "paletteAsset": tileset["palette"]}), encoding="utf-8")

    directory = project / "tile_anims" / "test"
    info = fe8_tileanim.create(directory, fe8_tileanim.vanilla_frames(data, 5), name="Test", source=5,
                               tileset_id=TILESET, palette160=palette, bank=1, target=target)
    # As in Aseprite: keep 3 of the 16 frames, paint them and give them new durations.
    width, height, pixels, colours = fe8_banim._indexed_pixels((directory / "sheet.png").read_bytes())
    rows = fe8_tileanim.frame_height(info["tilesPerFrame"])
    pixels = pixels[:width * rows * len(DURATIONS)]
    for n, colour in enumerate((15, 3, 7)):
        for tile_y in range(0, rows, 8):
            for y in range(tile_y, tile_y + 6):
                at = (n * rows + y) * width
                pixels[at:at + width] = bytes([colour]) * width
    (directory / "sheet.png").write_bytes(fe8_banim.encode_indexed_png(
        width, rows * len(DURATIONS), pixels, colours))
    info["frames"] = [{"duration": d} for d in DURATIONS]
    fe8_tileanim.save_info(directory, info)

    # Put metatiles made of animated tiles on screen.
    config = fe8_banim.unlz77(data, struct.unpack_from(
        "<I", data, fe8_tileanim.ASSET_TABLE + 4 * tileset["config"])[0] - 0x08000000)
    animated = next(m for m in range(1024) if all(
        0x100 <= c & 0x3FF < 0x180 for c in struct.unpack_from("<4H", config, m * 8)))
    path = project / "chapters" / "ch01.json"
    chapter = json.loads(path.read_text(encoding="utf-8"))
    chapter["map"].pop("destructibles")
    chapter["map"]["legend"]["~"] = animated * 4
    for y in (4, 5, 6):
        row = chapter["map"]["rows"][y]
        chapter["map"]["rows"][y] = row[:4] + "~~~~" + row[8:]
    path.write_text(json.dumps(chapter), encoding="utf-8")
    return project


def magenta_pixels(emu, name):
    emu.shot(name)
    with open(WORK / f"{name}.ppm", "rb") as file:
        _, size, _, body = file.read().split(b"\n", 3)
    width, height = map(int, size.split())
    body = body[:width * height * 3]
    rgba = b"".join(body[i:i + 3] + b"\xff" for i in range(0, len(body), 3))
    (WORK / f"{name}.png").write_bytes(fe8_gfx.encode_png(width, height, rgba))
    return sum(body[i] > 230 and body[i + 2] > 230 and body[i + 1] < 40 for i in range(0, len(body), 3))


def play(rom, project, label):
    test_rom.TEST = WORK
    frames = [gfx for _, gfx in fe8_tileanim.load(project / "tile_anims" / "test")[1]]
    words = [struct.unpack_from("<I", gfx)[0] for gfx in frames]
    check(len(set(words)) == len(frames), "test frames must differ in their first word")
    emu = test_mechanics.Game(rom)
    emu.deadline = time.monotonic() + 240
    try:
        for i in range(300):
            if emu.read(MAP_SIZE, 2) == 15:
                break
            emu.tap(START if i < 6 else A, 60)
        check(emu.read(MAP_SIZE, 2) == 15, "custom map did not load")
        emu.advance_until(lambda: emu.cursor() == (2, 8), "the first player phase")
        emu.wait(120)

        runs, seen = [], {}
        for tick in range(3 * sum(DURATIONS)):
            emu.wait(1)
            word = emu.read(VRAM, 4)
            check(word in words, f"VRAM tile 0x100 holds none of the custom frames ({word:#010x})")
            frame = words.index(word)
            if runs and runs[-1][0] == frame:
                runs[-1][1] += 1
                # Mid-frame: the copy is complete, so compare all of it and look at the screen.
                if runs[-1][1] == 4 and frame not in seen:
                    size = len(frames[frame])
                    got = b"".join(emu.read(VRAM + at, 4).to_bytes(4, "little") for at in range(0, size, 4))
                    check(got == frames[frame], f"frame {frame} in VRAM differs from the sheet")
                    seen[frame] = magenta_pixels(emu, f"{label}-frame{frame}")
            else:
                runs.append([frame, 1])
        full = runs[1:-1]
        check(len(full) >= 5, f"too few frame changes: {runs}")
        for (frame, length), (following, _) in zip(full, runs[2:]):
            check(following == (frame + 1) % len(frames), f"frames out of order: {runs}")
            check(length == DURATIONS[frame], f"frame {frame} lasted {length} ticks, not {DURATIONS[frame]}")
        passed(f"mGBA ({label}): {len(seen)} custom frames in VRAM, cycling every {DURATIONS} ticks")
        check(len(seen) == len(frames), f"only saw frames {sorted(seen)}")
        check(seen[0] > seen[1] + 500 and seen[0] > seen[2] + 500,
              f"the painted frame is not visible on the map (magenta pixels {seen})")
        passed(f"mGBA ({label}): the map on screen changes with the frames (magenta {seen})")
    finally:
        emu.close()


def main():
    base_rom = os.environ.get("FE8_US_ROM") or build_rom.DEFAULT_BASE_ROM
    shutil.rmtree(WORK, ignore_errors=True)
    WORK.mkdir(parents=True)
    try:
        data = open(base_rom, "rb").read()
        test_round_trip(data)
        for label, target in (("replace", {"objAnimId": 5}), ("tileset", {"tileset": TILESET})):
            project = make_project(data, target)
            out = WORK / f"build-{label}"
            hooks, _ = build_rom.build(base_rom, project, out)
            rom = (out / "MyHack.gba").read_bytes()
            check(test_rom.apply_bps(data, (out / "MyHack.bps").read_bytes()) == rom,
                  "BPS does not reproduce the ROM")
            entry, = hooks["custom_tile_anims"]
            record = fe8_tileanim.CHAPTER_TABLE + fe8_tileanim.OBJ_ANIM_FIELD
            if label == "replace":
                check(entry["assetId"] == 5 and rom[record] == 5, "vanilla animation was not repointed")
                check(any(r["table"] == "gChapterDataAssetTable" and r["index"] == 5
                          for r in hooks["repointed"]), "hooks.json lacks the repoint")
            else:
                check(entry["assetId"] == fe8_tileanim.ASSET_COUNT and rom[record] == entry["assetId"],
                      "chapter objAnimId was not patched")
            passed(f"built ({label}: asset {entry['assetId']}); BPS round trip")
            play(out / "MyHack.gba", project, label)
    except (AssertionError, build_rom.BuildError, fe8_tileanim.TileAnimError, OSError) as error:
        print(f"FAIL  {error}", file=sys.stderr)
        return 1
    print("all tile animation tests passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
