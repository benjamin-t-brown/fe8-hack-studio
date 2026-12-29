#!/usr/bin/env python3
"""Custom and cloned map tilesets: python tools/test_tileset.py

1. The obj1/obj2 sheets of every vanilla tileset, exported in every palette bank,
   compile back byte for byte (and so does an RGBA re-save of one).
2. The starter map on a cloned tileset with painted obj1 pixels is built: new
   asset entries in a relocated table, vanilla entries untouched, BPS round trip.
   In mGBA the painted 4bpp tiles must be in BG VRAM and show on screen.
3. A clone of another tileset works on the same ROM slot, and an in-place edit
   repoints the vanilla asset.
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
from test_tileanim import magenta_pixels
import test_tileanim

import build_rom
import fe8_gfx
import fe8_tileanim
import fe8_tileset

sys.path.insert(0, str(test_rom.ROOT / "server"))
import projects  # noqa: E402

WORK = test_rom.ROOT / "build" / "test" / "tileset"
VRAM = 0x06008000
ANIM = slice(fe8_tileanim.FIRST_TILE * 32, (fe8_tileanim.FIRST_TILE + fe8_tileanim.MAX_TILES) * 32)
MAGENTA = 0x7C1F
RECORD = fe8_tileanim.CHAPTER_TABLE  # the starter chapter is ROM slot 0


def entry_pointer(rom, table, index):
    return struct.unpack_from("<I", rom, table + 4 * index)[0] - 0x08000000


def test_round_trip(data):
    directory = WORK / "vanilla"
    directory.mkdir(parents=True)
    seen, sheets = set(), 0
    for entry in fe8_tileanim.tilesets(data):
        palette = fe8_tileanim.tileset_palette(data, entry)
        for sheet in fe8_tileset.SHEETS:
            if not entry[sheet]:
                continue
            blob = fe8_tileset.vanilla_asset(data, entry[sheet])
            for bank in range(10):
                if (entry[sheet], entry["palette"], bank) in seen:
                    continue
                seen.add((entry[sheet], entry["palette"], bank))
                colors = palette[bank * 16:bank * 16 + 16]
                path = directory / f"{sheet}.png"
                fe8_tileset.write_png(path, blob, colors)
                png = path.read_bytes()
                check(png[25] == 3 and b"PLTE" in png and b"tRNS" in png, "sheet is not an indexed PNG")
                check(fe8_tileset.read_png(path, colors, len(blob) // 32) == blob,
                      f"tileset {entry['id']} {sheet} bank {bank}: tiles differ")
                sheets += 1
    check(sheets >= 24, "too few sheets")
    passed(f"{sheets} vanilla obj sheets round-trip pixel-exact")

    # An editor that saves RGBA is mapped back onto the preview bank.
    colors = [0] + [i * 0x421 for i in range(1, 16)]
    blob = fe8_tileset.vanilla_asset(data, fe8_tileanim.tilesets(data)[0]["obj1"])
    fe8_tileset.write_png(directory / "rgba.png", blob, colors)
    width, height, pixels, _ = fe8_tileset.fe8_banim.load_sheet((directory / "rgba.png").read_bytes(), colors)
    table = [bytes(fe8_tileset.fe8_banim.rgb(c)) + (b"\0" if i == 0 else b"\xff") for i, c in enumerate(colors)]
    (directory / "rgba.png").write_bytes(fe8_gfx.encode_png(width, height, b"".join(table[p] for p in pixels)))
    check(fe8_tileset.read_png(directory / "rgba.png", colors, len(blob) // 32) == blob, "RGBA re-save differs")
    passed("an RGBA re-save compiles to the same tiles")


def make_project(store, data, source, name):
    """The starter project with its map on a clone of tileset `source`."""
    slug = store.create(name, "starter")["slug"]
    clone = store.clone_tileset(slug, source, {"name": "Test clone"})
    directory = store.path(slug)
    entry = store.tilesets(slug)[-1]
    check(entry["id"] == clone["id"] == len(fe8_tileanim.tilesets(data)) + 1 and entry["custom"],
          "the clone did not get a new tileset id")
    path = directory / "maps" / "ch01.json"
    game_map = json.loads(path.read_text(encoding="utf-8"))
    game_map["tileset"] = {r: entry[r] for r in fe8_tileset.ROLES}
    path.write_text(json.dumps(game_map), encoding="utf-8")
    return slug, clone["id"]


def paint(store, data, slug, tileset_id):
    """As in Aseprite: paint stripes over the tiles of the map's most common metatiles."""
    directory = store.path(slug) / "custom_tilesets" / str(tileset_id)
    doc = directory / "tileset.json"
    info = json.loads(doc.read_text(encoding="utf-8"))
    for bank in range(10):
        info["palette"][bank * 16 + 15] = MAGENTA
    info["colors"] = info["palette"][info["previewBank"] * 16:info["previewBank"] * 16 + 16]
    doc.write_text(json.dumps(info), encoding="utf-8")

    game_map = json.loads((store.path(slug) / "maps" / "ch01.json").read_text(encoding="utf-8"))
    values = [game_map["legend"][c] for row in game_map["rows"] for c in row]
    common = sorted(set(values), key=values.count, reverse=True)[:3]
    source, _ = fe8_tileset.source_entry(data, store.path(slug), tileset_id)
    config = fe8_tileset.vanilla_asset(data, source["config"])
    tiles = {c & 0x3FF for v in common for c in struct.unpack_from("<4H", config, v // 4 * 8)}
    tiles = [t for t in tiles if t and not 0x100 <= t < 0x180]
    check(tiles, "no static tiles to paint")

    path = directory / "obj1.png"
    width, height, pixels, colours = fe8_tileset.fe8_banim._indexed_pixels(path.read_bytes())
    for tile in tiles:
        for y in range(6):
            at = (tile // 32 * 8 + y) * width + tile % 32 * 8
            pixels[at:at + 8] = bytes([15]) * 8
    path.write_bytes(fe8_tileset.fe8_banim.encode_indexed_png(width, height, pixels, colours))
    return tiles


def build(base_rom, store, slug, label, **options):
    out = WORK / f"build-{label}"
    hooks, _ = build_rom.build(base_rom, store.path(slug), out, **options)
    rom = (out / "MyHack.gba").read_bytes()
    if not options:
        data = open(base_rom, "rb").read()
        check(test_rom.apply_bps(data, (out / "MyHack.bps").read_bytes()) == rom, "BPS does not reproduce the ROM")
    return hooks, rom, out / "MyHack.gba"


def live_table(hooks, rom):
    moved = [r for r in hooks["repointed"]
             if r["table"] == "gChapterDataAssetTable" and r["old"] == 0x08000000 + fe8_tileanim.ASSET_TABLE]
    return moved[0]["new"] - 0x08000000 if moved else fe8_tileanim.ASSET_TABLE


def play(path, gfx):
    test_rom.TEST = test_tileanim.WORK = WORK
    emu = test_mechanics.Game(path)
    emu.deadline = time.monotonic() + 240
    try:
        for i in range(300):
            if emu.read(MAP_SIZE, 2) == 15:
                break
            emu.tap(START if i < 6 else A, 60)
        check(emu.read(MAP_SIZE, 2) == 15, "custom map did not load")
        emu.advance_until(lambda: emu.cursor() == (2, 8), "the first player phase")
        emu.wait(120)
        got = bytearray(b"".join(emu.read(VRAM + at, 4).to_bytes(4, "little") for at in range(0, len(gfx), 4)))
        want = bytearray(gfx)
        got[ANIM] = want[ANIM] = bytes(ANIM.stop - ANIM.start)  # written by the tile animation
        differing = sorted({i // 32 for i in range(len(want)) if got[i] != want[i]})
        check(not differing, f"BG VRAM differs from the sheet in tiles {[hex(t) for t in differing[:20]]}")
        passed(f"mGBA: all {len(want) // 32} static tiles of the custom obj1 are in BG VRAM")
        magenta = magenta_pixels(emu, "map")
        check(magenta > 1000, f"the painted tiles are not visible on the map ({magenta} magenta pixels)")
        passed(f"mGBA: the painted tiles show on the map ({magenta} magenta pixels)")
    finally:
        emu.close()


def main():
    base_rom = os.environ.get("FE8_US_ROM") or build_rom.DEFAULT_BASE_ROM
    shutil.rmtree(WORK, ignore_errors=True)
    WORK.mkdir(parents=True)
    try:
        data = open(base_rom, "rb").read()
        test_round_trip(data)

        store = projects.ProjectStore(WORK / "projects")
        slug, tileset_id = make_project(store, data, 1, "clone")
        source = fe8_tileanim.tileset(data, 1)
        hooks, rom, _ = build(base_rom, store, slug, "unedited")
        check(rom[RECORD + 4:RECORD + 8] == data[RECORD + 4:RECORD + 8], "an unedited clone should share assets")

        tiles = paint(store, data, slug, tileset_id)
        gfx = fe8_tileset.sheet_gfx(data, store.path(slug), tileset_id, "obj1")
        check(gfx != fe8_tileset.vanilla_asset(data, source["obj1"]), "painting changed nothing")
        hooks, rom, path = build(base_rom, store, slug, "clone")
        entry, = hooks["custom_tilesets"]
        obj1, palette = entry["assets"]["obj1"], entry["assets"]["palette"]
        check(min(obj1, palette) >= fe8_tileanim.ASSET_COUNT, "no new asset entries")
        check(rom[RECORD + 4:RECORD + 8] == bytes(entry["assets"][r] for r in fe8_tileset.ROLES),
              "ROMChapterData was not patched")
        table = live_table(hooks, rom)
        check(table != fe8_tileanim.ASSET_TABLE, "gChapterDataAssetTable was not relocated")
        check(fe8_tileset.fe8_banim.unlz77(rom, entry_pointer(rom, table, obj1)) == gfx, "packed obj1 differs")
        for role in ("obj1", "palette", "config"):
            check(entry_pointer(rom, table, source[role]) == entry_pointer(data, fe8_tileanim.ASSET_TABLE, source[role]),
                  f"vanilla {role} was modified")
        passed(f"painted {len(tiles)} tiles: obj1 is new asset {obj1}, vanilla assets untouched, BPS round trip")
        _, quick, _ = build(base_rom, store, slug, "quickboot", chapter="ch01")
        check(quick[RECORD + 4:RECORD + 8] == rom[RECORD + 4:RECORD + 8], "quick boot lost the custom tileset")
        play(path, gfx)

        slug, tileset_id = make_project(store, data, 2, "other")
        # Tile numbers mean other things on tileset 2: drop what depends on the terrain under it.
        path = store.path(slug) / "chapters" / "ch01.json"
        chapter = json.loads(path.read_text(encoding="utf-8"))
        chapter["triggers"] = [t for t in chapter["triggers"] if t["type"] == "area"]
        path.write_text(json.dumps(chapter), encoding="utf-8")
        path = store.path(slug) / "maps" / "ch01.json"
        game_map = json.loads(path.read_text(encoding="utf-8"))
        game_map.pop("destructibles", None)
        path.write_text(json.dumps(game_map), encoding="utf-8")
        hooks, rom, _ = build(base_rom, store, slug, "other")
        other = fe8_tileanim.tileset(data, 2)
        check(rom[RECORD + 4:RECORD + 8] == bytes(other[r] for r in fe8_tileset.ROLES)
              and rom[RECORD + 9] == next(iter(fe8_tileanim.tileset_anim_ids(data, 2))),
              "slot 0 did not switch to the other tileset and its animation")
        passed("a clone of tileset 2 builds on ROM slot 0 with that tileset's animation")

        slug = store.create("inplace", "starter")["slug"]
        sheet = store.path(slug) / store.export_tileset_sheet(slug, 1, {"sheet": "obj1"})["file"]
        hooks, rom, _ = build(base_rom, store, slug, "inplace-unedited")
        check(hooks["tileset_graphics"] == [], "an unedited export must not be repointed")
        width, height, pixels, colours = fe8_tileset.fe8_banim._indexed_pixels(sheet.read_bytes())
        pixels[width * 8:width * 9] = bytes([15]) * width
        sheet.write_bytes(fe8_tileset.fe8_banim.encode_indexed_png(width, height, pixels, colours))
        hooks, rom, _ = build(base_rom, store, slug, "inplace")
        check(hooks["tileset_graphics"] == [source["obj1"]], "vanilla obj1 was not repointed")
        check(fe8_tileset.fe8_banim.unlz77(rom, entry_pointer(rom, fe8_tileanim.ASSET_TABLE, source["obj1"]))
              == fe8_tileset.sheet_gfx(data, store.path(slug), 1, "obj1"), "in-place obj1 differs")
        passed("an in-place edit repoints the vanilla obj1 asset")
    except (AssertionError, build_rom.BuildError, fe8_tileset.TilesetError, projects.ProjectError,
            OSError) as error:
        print(f"FAIL  {error}", file=sys.stderr)
        return 1
    print("all tileset tests passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
