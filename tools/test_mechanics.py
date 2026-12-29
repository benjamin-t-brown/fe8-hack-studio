#!/usr/bin/env python3
"""Tests for the shared-C mechanics (mechanics/*.c).

1. Host: compiles them as standard C (-Werror -pedantic) and runs unit tests
   against a config packed by build_rom.py.
2. GBA: compiles them to ARM7TDMI Thumb and checks a mechanics test build of
   the ROM (hooks, data patches, config, BPS, determinism).
3. Plays that ROM in libmgba: every mechanic, through the real game menus.

Environment as for tools/test_rom.py (FE8_US_ROM, MSYS2_BIN) plus ARM_PREFIX
and HOST_CC.
"""
import json
import os
import shutil
import struct
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.dont_write_bytecode = True
import build_rom  # noqa: E402
import test_rom  # noqa: E402
from test_rom import A, B, DOWN, LEFT, RIGHT, UP, START, check, passed, run  # noqa: E402

WORK = test_rom.TEST / "mechanics"
SELECT = 4
MECH = ROOT / "mechanics"
GBA = 0x08000000

HOST_TEST = r"""
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "mechanics.h"

#define CHECK(x) do { if (!(x)) { printf("line %d: %s\n", __LINE__, #x); return 1; } } while (0)

/* Items: low byte id; 1 sword, 31 axe, 20 rankless lance, 108 vulnerary. */
static int Type(void *ctx, uint16_t item)
{
    (void)ctx;
    switch (item & 0xFF) {
    case 1: return 0;
    case 31: return 2;
    case 20: return MECH_RANKLESS_TYPE;
    default: return 9;
    }
}

static uint32_t Attributes(void *ctx, uint16_t item)
{
    (void)ctx;
    return (item & 0xFF) == 108 ? 0 : MECH_IA_WEAPON;
}

/* 6x5 map: '#' impassable, 'u' a unit. */
static const char *MAP[] = { "......", "......", "....#.", "..u...", "......" };
static int Occupied(void *ctx, int x, int y) { (void)ctx; return MAP[y][x] == 'u'; }
static int Passable(void *ctx, int x, int y) { (void)ctx; return MAP[y][x] != '#'; }
/* ctx: the one set flag. An ally stands on (3,2). */
static int FlagSet(void *ctx, int flag) { return flag == *(const int *)ctx; }
static int Ally(void *ctx, int x, int y) { (void)ctx; return x == 3 && y == 2; }

/* A straight walk of `length` tiles (with the start) from (x,y). */
static int Walk(const struct MechConfig *cfg, int chapter, int setFlag, int x, int y, int dx, int dy,
                int length, struct MechStop *stop)
{
    struct MechInterceptHost host = { FlagSet, Ally, 0 };
    struct MechTile path[16];
    int i;

    host.ctx = &setFlag;
    for (i = 0; i < length; i++) {
        path[i].x = (uint8_t)(x + dx * i);
        path[i].y = (uint8_t)(y + dy * i);
    }
    return Mech_FindIntercept(cfg, chapter, path, length, &host, stop);
}

static int TestIntercept(const struct MechConfig *cfg)
{
    struct MechStop s;

    /* rect (4,4)-(6,6), flag 9, entered from all four directions */
    CHECK(Walk(cfg, 0, 0, 2, 5, 1, 0, 7, &s) && s.step == 2 && s.x == 4 && s.y == 5);
    CHECK(Walk(cfg, 0, 0, 9, 5, -1, 0, 7, &s) && s.step == 3 && s.x == 6 && s.y == 5);
    CHECK(Walk(cfg, 0, 0, 5, 1, 0, 1, 7, &s) && s.step == 3 && s.x == 5 && s.y == 4);
    CHECK(Walk(cfg, 0, 0, 5, 8, 0, -1, 7, &s) && s.step == 2 && s.x == 5 && s.y == 6);
    /* flag already set, other chapter, and a path that misses the rect */
    CHECK(!Walk(cfg, 0, 9, 2, 5, 1, 0, 7, &s));
    CHECK(!Walk(cfg, 1, 0, 2, 5, 1, 0, 7, &s));
    CHECK(!Walk(cfg, 0, 0, 2, 7, 1, 0, 7, &s));
    CHECK(!Walk(cfg, 0, 0, 2, 5, 1, 0, 2, &s)); /* stops short of it */
    CHECK(!Walk(cfg, 0, 0, 5, 5, 1, 0, 1, &s)); /* standing still inside */
    /* rect (3,2)-(4,2): the ally's tile is walked through to the next one */
    CHECK(Walk(cfg, 0, 0, 1, 2, 1, 0, 6, &s) && s.step == 3 && s.x == 4 && s.y == 2);
    CHECK(!Walk(cfg, 0, 0, 3, 0, 0, 1, 4, &s));
    return 0;
}

static int TestFootprint(const struct MechConfig *cfg)
{
    static const int SIZES[][2] = { { 2, 1 }, { 2, 2 }, { 3, 3 } };
    const struct MechGrid grid = { 6, 5, Occupied, Passable, 0 };
    uint8_t cells[5][6], *map[5];
    uint8_t list[4][4] = { { 1, 1, 0x80, 0 }, { 2, 2, 5, 1 } };
    struct MechRect rect = { 0, 0, 1, 1 }, other = { 0, 0, 1, 1 };
    int i, x, y, w, h;

    /* lookup: class entry, character override, plain units */
    CHECK(Mech_Footprint(cfg, 1, 10, &w, &h) && w == 2 && h == 2);
    CHECK(Mech_Footprint(cfg, 7, 10, &w, &h) && w == 3 && h == 3);
    CHECK(!Mech_Footprint(cfg, 8, 10, &w, &h) && w == 1 && h == 1);
    CHECK(Mech_Footprint(cfg, 9, 11, &w, &h) && w == 2 && h == 1);
    CHECK(!Mech_Footprint(cfg, 1, 99, &w, &h) && w == 1 && h == 1);

    for (i = 0; i < 3; i++) {
        int stamped = 0;

        for (y = 0; y < 5; y++) {
            map[y] = cells[y];
            memset(cells[y], 0, 6);
        }
        rect.x = 1;
        rect.y = 1;
        rect.width = SIZES[i][0];
        rect.height = SIZES[i][1];
        /* nothing is stamped unless the unit is on the map at its anchor */
        Mech_StampFootprint(map, 6, 5, &rect, 0x81);
        CHECK(!map[1][1] && !map[1][2]);
        map[1][1] = 0x81;
        Mech_StampFootprint(map, 6, 5, &rect, 0x81);
        for (y = 0; y < 5; y++)
            for (x = 0; x < 6; x++) {
                CHECK((map[y][x] == 0x81) == Mech_FootprintContains(&rect, x, y));
                stamped += map[y][x] != 0;
            }
        CHECK(stamped == SIZES[i][0] * SIZES[i][1]);
    }
    /* clipped at the edge, and another unit's tile is kept */
    for (y = 0; y < 5; y++)
        memset(cells[y], 0, 6);
    rect.x = 4;
    rect.y = 3;
    rect.width = rect.height = 3;
    map[3][4] = 2;
    map[4][5] = 9;
    Mech_StampFootprint(map, 6, 5, &rect, 2);
    CHECK(map[3][5] == 2 && map[4][4] == 2 && map[4][5] == 9);

    /* passability: '#' at (4,2), a unit at (2,3) */
    rect.width = 2;
    rect.height = 1;
    rect.x = 0; rect.y = 0; CHECK(Mech_FootprintFits(&grid, &rect));
    rect.x = 4; CHECK(Mech_FootprintFits(&grid, &rect));
    rect.x = 5; CHECK(!Mech_FootprintFits(&grid, &rect));  /* off the map */
    rect.x = -1; CHECK(!Mech_FootprintFits(&grid, &rect));
    rect.x = 3; rect.y = 2; CHECK(!Mech_FootprintFits(&grid, &rect)); /* wall on the right tile */
    rect.x = 1; rect.y = 3; CHECK(!Mech_FootprintFits(&grid, &rect)); /* unit on the right tile */
    rect.width = rect.height = 2;
    rect.x = 0; rect.y = 0; CHECK(Mech_FootprintFits(&grid, &rect));
    rect.x = 3; rect.y = 1; CHECK(!Mech_FootprintFits(&grid, &rect));
    rect.width = rect.height = 3;
    rect.x = 0; rect.y = 0; CHECK(Mech_FootprintFits(&grid, &rect));
    rect.x = 2; rect.y = 0; CHECK(!Mech_FootprintFits(&grid, &rect));
    rect.x = 0; rect.y = 3; CHECK(!Mech_FootprintFits(&grid, &rect));

    /* nearest tile and distance between footprints */
    rect.x = 5; rect.y = 6; rect.width = rect.height = 2;
    Mech_FootprintNearest(&rect, 9, 7, &x, &y);
    CHECK(x == 6 && y == 7);
    Mech_FootprintNearest(&rect, 0, 0, &x, &y);
    CHECK(x == 5 && y == 6);
    other.x = 7; other.y = 7;
    CHECK(Mech_FootprintDistance(&rect, &other) == 1 && Mech_FootprintDistance(&other, &rect) == 1);
    other.x = 6; other.y = 9;
    CHECK(Mech_FootprintDistance(&rect, &other) == 2);
    other.x = 2; other.y = 5;
    CHECK(Mech_FootprintDistance(&rect, &other) == 4);

    /* the closest pair of tiles is as far apart as the footprints */
    other.width = other.height = 3;
    for (other.y = 0; other.y < 12; other.y++)
        for (other.x = 0; other.x < 12; other.x++) {
            int ax, ay, bx, by;

            Mech_FootprintClosest(&rect, &other, &ax, &ay, &bx, &by);
            CHECK(Mech_FootprintContains(&rect, ax, ay) && Mech_FootprintContains(&other, bx, by));
            CHECK(abs(ax - bx) + abs(ay - by) == Mech_FootprintDistance(&rect, &other));
        }

    /* target deduplication */
    CHECK(Mech_HasTarget(&list[0][0], 4, 2, -128, 0)); /* red ids arrive sign-extended */
    CHECK(Mech_HasTarget(&list[0][0], 4, 2, 5, 1));
    CHECK(!Mech_HasTarget(&list[0][0], 4, 2, 5, 0));
    CHECK(!Mech_HasTarget(&list[0][0], 4, 1, 5, 1));
    return 0;
}

static int TestGiant(const struct MechConfig *cfg)
{
    const struct MechGiant *giant = Mech_GiantSprite(cfg, 107);
    int dx, dy, w, h;

    CHECK(giant && giant->size == 4 && giant->frames[0] == 0x08C00000u && giant->frames[2] == 0x08C00200u);
    CHECK(Mech_GiantSprite(cfg, 10) && Mech_GiantSprite(cfg, 10)->size == 3);
    CHECK(!Mech_GiantSprite(cfg, 11));
    CHECK(Mech_GiantFrame(0) == 0 && Mech_GiantFrame(31) == 0 && Mech_GiantFrame(32) == 1);
    CHECK(Mech_GiantFrame(36) == 2 && Mech_GiantFrame(67) == 2 && Mech_GiantFrame(68) == 1);
    Mech_GiantOrigin(1, 1, &dx, &dy);
    CHECK(dx == -24 && dy == -48);
    Mech_GiantOrigin(2, 2, &dx, &dy);
    CHECK(dx == -16 && dy == -32);
    Mech_GiantOrigin(3, 3, &dx, &dy);
    CHECK(dx == -8 && dy == -16);
    Mech_ObjTiles(0, 2, &w, &h);
    CHECK(w == 4 && h == 4);
    Mech_ObjTiles(2, 2, &w, &h);
    CHECK(w == 2 && h == 4);
    Mech_ObjTiles(1, 3, &w, &h);
    CHECK(w == 8 && h == 4);
    CHECK(Mech_TilesOverlap(0x200, 4, 4, 0x200, 4, 4));
    CHECK(Mech_TilesOverlap(0x200, 4, 4, 0x263, 1, 1));
    CHECK(!Mech_TilesOverlap(0x200, 4, 4, 0x204, 4, 4));
    CHECK(!Mech_TilesOverlap(0x200, 4, 4, 0x280, 4, 4));
    CHECK(Mech_TilesOverlap(0x200, 4, 4, 0x1E2, 8, 4));
    return 0;
}

int main(int argc, char **argv)
{
    static struct MechConfig cfg;
    const struct MechItemDb db = { Type, Attributes, 0 };
    const struct MechGrid grid = { 6, 5, Occupied, Passable, 0 };
    const struct MechBlockState blocks[] = { { 2, 1, 0 }, { 3, 2, 1 }, { 1, 3, 2 }, { 0, 0, 3 } };
    const uint16_t axe[] = { 31, 108 }, gated[] = { 31, 1 }, none[] = { 0 }, listed[] = { 20 };
    struct MechPush push;
    FILE *f;
    int x = -1, y = -1, hp = 10;

    CHECK(argc == 2 && (f = fopen(argv[1], "rb")));
    CHECK(fread(&cfg, 1, sizeof(cfg), f) == sizeof(cfg) && fgetc(f) == EOF);
    fclose(f);
    CHECK(cfg.magic == MECH_CONFIG_MAGIC);
    CHECK(cfg.interceptCount == 2);
    CHECK(!TestIntercept(&cfg));
    CHECK(!TestFootprint(&cfg));
    CHECK(!TestGiant(&cfg));

    /* inventory-gated retaliation: config allows swords and item 20 */
    CHECK(!Mech_CanCounter(&cfg, axe, 2, &db));
    CHECK(Mech_CanCounter(&cfg, gated, 2, &db));
    CHECK(!Mech_CanCounter(&cfg, none, 1, &db));
    CHECK(Mech_CanCounter(&cfg, listed, 1, &db));
    CHECK(!Mech_ItemIsCounterEligible(&cfg, 108, &db));
    cfg.counterTypeMask = MECH_COUNTER_ANY;
    CHECK(Mech_CanCounter(&cfg, none, 1, &db));

    /* rankless weapon */
    CHECK(Mech_IsRankless(&cfg, MECH_RANKLESS_TYPE) && !Mech_IsRankless(&cfg, 1));
    CHECK(Mech_CanUseRankless(MECH_IA_WEAPON, 1));
    CHECK(!Mech_CanUseRankless(MECH_IA_WEAPON | MECH_IA_MAGIC, 1));
    CHECK(!Mech_CanUseRankless(0, 0));
    CHECK(Mech_WeaponExp(&cfg, MECH_RANKLESS_TYPE, 40) == -1 && Mech_WeaponExp(&cfg, 0, 40) == 40);
    CHECK(!strcmp(Mech_WeaponTypeName(&cfg, MECH_RANKLESS_TYPE), "Void"));
    CHECK(Mech_WeaponTypeName(&cfg, 0) == 0);

    /* teleporter: chapter 0 pairs (1,1)<->(4,4) and (0,4)<->(2,3), which holds a unit */
    CHECK(Mech_Teleport(&cfg, 0, &grid, 1, 1, &x, &y) && x == 4 && y == 4);
    CHECK(Mech_Teleport(&cfg, 0, &grid, 4, 4, &x, &y) && x == 1 && y == 1);
    CHECK(Mech_TeleportDestination(&cfg, 0, 0, 4, &x, &y) && x == 2 && y == 3);
    CHECK(!Mech_Teleport(&cfg, 0, &grid, 0, 4, &x, &y));
    CHECK(!Mech_Teleport(&cfg, 1, &grid, 1, 1, &x, &y));
    CHECK(!Mech_Teleport(&cfg, 0, &grid, 5, 0, &x, &y));

    /* pushable blocks and pressure plates */
    CHECK(Mech_BlockAt(blocks, 4, 3, 2) == 1 && Mech_BlockAt(blocks, 4, 5, 4) == -1);
    CHECK(Mech_CheckPush(&grid, blocks, 4, 2, 2, MECH_NORTH, &push));
    CHECK(push.block == 0 && push.fromX == 2 && push.fromY == 1 && push.toX == 2 && push.toY == 0);
    CHECK(!Mech_CheckPush(&grid, blocks, 4, 2, 2, MECH_EAST, &push));  /* wall behind */
    CHECK(!Mech_CheckPush(&grid, blocks, 4, 2, 2, MECH_SOUTH, &push)); /* no block */
    CHECK(Mech_CheckPush(&grid, blocks, 4, 2, 3, MECH_WEST, &push));
    CHECK(!Mech_CheckPush(&grid, blocks, 4, 1, 0, MECH_WEST, &push));  /* off the map */
    CHECK(Mech_CheckPush(&grid, blocks, 4, 0, 1, MECH_NORTH, &push) == 0); /* map edge */
    CHECK(!Mech_CheckPush(&grid, blocks, 4, 2, 2, MECH_DIRECTIONS, &push));
    CHECK(Mech_PlateFlag(&cfg, 0, 2, 0) == 9 && !Mech_PlateFlag(&cfg, 0, 2, 1));
    CHECK(!Mech_PlateFlag(&cfg, 1, 2, 0));

    /* destructible obstacles */
    CHECK(!Mech_DamageObstacle(&hp, 4) && hp == 6);
    CHECK(Mech_DamageObstacle(&hp, 40) && hp == 0);
    puts("host ok");
    return 0;
}
"""


def host_compiler():
    for name in (os.environ.get("HOST_CC"), str(Path(test_rom.MSYS2_BIN) / "gcc.exe"), "gcc", "clang", "cc"):
        if name and shutil.which(name):
            return shutil.which(name)
    raise AssertionError("no host C compiler (set HOST_CC)")


def test_host():
    config = {"counter_types": 1 << 0, "counter_items": [20], "rankless_type": build_rom.RANKLESS_TYPE,
              "rankless_name": "Void", "teleporters": [(0, 1, 1, 4, 4), (0, 0, 4, 2, 3)],
              "blocks": [(0, 2, 1, 4, 8)], "plates": [(0, 2, 0, 9)],
              "intercepts": [(0, 4, 4, 6, 6, 9), (0, 3, 2, 4, 2, 10)],
              "footprints": [(0, 10, 2, 2), (7, 10, 3, 3), (8, 10, 1, 1), (0, 11, 2, 1)],
              "giants": [(107, 4, (0x08C00000, 0x08C00100, 0x08C00200)),
                         (10, 3, (0x08C00300, 0x08C00400, 0x08C00500))]}
    (WORK / "config.bin").write_bytes(build_rom.pack_mech_config(config))
    (WORK / "host_test.c").write_text(HOST_TEST, encoding="utf-8")
    exe = WORK / "host_test.exe"
    cc = host_compiler()
    for standard in ("-std=c99", "-std=c11"):
        result = run([cc, standard, "-Wall", "-Wextra", "-Werror", "-pedantic", "-I", MECH, "-o", exe,
                      WORK / "host_test.c", *(MECH / name for name in build_rom.MECH_SOURCES)], 120)
        check(not result.stderr.strip(), f"host compiler warnings:\n{result.stderr}")
    passed("host: all seven mechanics compile as C99 and C11 with no warnings")
    check("host ok" in run([exe, WORK / "config.bin"], 30).stdout, "host unit tests failed")
    passed("host: counter gating, rankless weapon, teleporter, push/plate, obstacle and intercept rules")
    passed("host: 2x1, 2x2 and 3x3 footprint stamping, passability, distance and target dedup")
    passed("host: giant sprite lookup, animation, anchoring and OBJ tile overlap")


def test_thumb():
    prefix = build_rom.arm_toolchain()
    for name in build_rom.MECH_SOURCES:
        obj = WORK / (name[:-2] + ".o")
        result = run([prefix + "gcc", *build_rom.MECH_CFLAGS, "-DMECH_GBA", "-I", MECH, "-c", "-o", obj,
                      MECH / name], 120)
        check(not result.stderr.strip(), f"{name}: ARM compiler warnings:\n{result.stderr}")
        attributes = run([prefix + "readelf", "-A", obj], 30).stdout
        check("Tag_CPU_arch: v4T" in attributes and "Thumb-1" in attributes, f"{name} is not ARMv4T Thumb")
    passed("GBA: all seven mechanics compile to ARM7TDMI Thumb with no warnings")


def giant_sheet(size):
    """An indexed 3-frame sheet with a different pattern in every frame and quadrant."""
    width = build_rom.fe8_gfx.FRAME_SIZES[size][0]
    indices = bytearray()
    for frame in range(3):
        for y in range(width):
            for x in range(width):
                inside = 4 <= x < width - 4 and 4 <= y < width - 2
                quadrant = (x * 2 >= width) + 2 * (y * 2 >= width)
                indices.append(1 + (quadrant * 3 + frame + (x // 4 + y // 4) % 2) % 15 if inside else 0)
    return bytes(indices)


def test_giant_assets(base_rom):
    gfx = build_rom.fe8_gfx
    rom = Path(base_rom).read_bytes()
    player, *others = [[struct.unpack_from("<H", rom, offset + 2 * i)[0] for i in range(16)]
                       for offset in gfx.MAP_PALETTE_OFFSETS.values()]
    for size, width in ((3, 48), (4, 64)):
        indices = giant_sheet(size)
        for palette in (player, *others[:2]):
            png = gfx.encode_indexed_png(width, width * 3, indices, palette)
            packed = gfx.pack_map_sprite(png, palette_bgr555=player, alt_palettes=others)
            check(packed["size_code"] == size and packed["sheet_indices"] == indices, f"{width}: indices changed")
        again = gfx.pack_map_sprite(packed["sheet_png"], size, player, others)
        check(again["sheet_png"] == packed["sheet_png"], f"{width}: PNG round trip differs")
        check(gfx.read_gba_indices(packed["sheet_png"])[:3] == (width, width * 3, bytearray(indices)),
              f"{width}: decoded sheet differs")
        check([len(f) for f in packed["giant_frames"]] == [2048] * 3 and len(packed["fallback_4bpp"]) == 1536,
              f"{width}: packed sizes")
        template = gfx.pack_map_sprite(gfx.giant_template_png(size, player), size, player, others)
        check(any(template["sheet_indices"]), "empty giant template")
    passed("assets: 48x48 and 64x64 indexed standing sheets round trip in every faction palette")


def make_project():
    """The demo project with every mechanic switched on in Chapter 1."""
    project = WORK / "project"
    shutil.rmtree(project, ignore_errors=True)
    shutil.copytree(ROOT / "project", project)

    def edit(name, change):
        path = project / name
        data = json.loads(path.read_text(encoding="utf-8"))
        change(data)
        path.write_text(json.dumps(data), encoding="utf-8")

    edit("campaign.json", lambda d: d.update(mechanics={
        "counterRule": {"types": ["sword"]}, "ranklessWeapon": {"items": ["iron_lance"], "name": "Void"}}))
    edit("items.json", lambda d: d["items"].update(iron_sword={"id": 1}))
    edit("units.json", lambda d: d["units"].update(
        eirika={"character": 1, "class": 2, "level": 1, "portrait": 2, "items": ["iron_lance", "rapier"]},
        breaker={"character": 3, "class": 7, "level": 1, "items": ["iron_lance"]},
        axeman={"character": 128, "class": 63, "level": 1, "items": ["iron_axe"], "ai": [0, 3, 0, 0]},
        gated={"character": 131, "class": 63, "level": 1, "items": ["iron_axe", "iron_sword"],
               "ai": [0, 3, 0, 0]}))

    def chapter(d):
        d["map"].update(
            teleporters=[{"a": {"floor": 0, "x": 6, "y": 9}, "b": {"floor": 0, "x": 13, "y": 9}}],
            pushBlocks=[{"floor": 0, "x": 3, "y": 8, "tile": d["map"]["legend"]["P"]}],
            floorTile=d["map"]["legend"]["."],
            plates=[{"x": 4, "y": 8, "flag": "plate", "doneFlag": "plated", "script": "reward"}],
            destructibles=[{"x": 2, "y": 3}])
        d["flags"].update(plate=9, plated=10)
        d["units"]["player"] = [{"unit": "eirika", "x": 2, "y": 8}, {"unit": "seth", "x": 6, "y": 6},
                                {"unit": "breaker", "x": 1, "y": 3}]
        d["waves"].update(guards=[{"unit": "axeman", "x": 9, "y": 5}, {"unit": "gated", "x": 10, "y": 6}],
                          reward=[{"unit": "axeman", "x": 0, "y": 6}])
        d["scripts"].update(opening=[{"load": "player"}, {"load": "guards"}], reward=[{"load": "reward"}])

    edit("chapters/ch01.json", chapter)
    return project


def test_rom_build(base_rom):
    project = make_project()
    out = WORK / "build"
    for target in (out, WORK / "again"):
        run([sys.executable, ROOT / "tools/build_rom.py", "--base-rom", base_rom, "--project", project,
             "--out", target], 120)
    for name in ("MyHack.gba", "MyHack.bps", "hooks.json"):
        check((out / name).read_bytes() == (WORK / "again" / name).read_bytes(), f"{name} is not deterministic")
    base = Path(base_rom).read_bytes()
    rom = (out / "MyHack.gba").read_bytes()
    check(test_rom.apply_bps(base, (out / "MyHack.bps").read_bytes()) == rom, "BPS does not reproduce the ROM")
    hooks = json.loads((out / "hooks.json").read_text(encoding="utf-8"))
    mech = hooks["mechanics"]
    blob = range(mech["address"], mech["address"] + mech["size"])
    entries = [h for h in hooks["custom_hooks"] if h["kind"] == "entry"]
    check(len(entries) == len(build_rom.MECH_HOOKS), "missing entry hooks in hooks.json")
    for hook in entries:
        offset = hook["address"] - GBA
        length = len(hook["original"]) // 2
        check(base[offset:offset + length].hex() == hook["original"] and hook["target"] - 1 in blob
              and struct.pack("<I", hook["target"]) in rom[offset:offset + length], f"bad hook {hook['name']}")
    kinds = {h["name"] for h in hooks["custom_hooks"]}
    check({"Portal", "Push N", "Push E", "Push S", "Push W", "Mech_TeleportASMC"} <= kinds, f"hooks: {kinds}")
    lance = build_rom.ITEM_TABLE + 20 * build_rom.ITEM_SIZE
    check(rom[lance + 7] == build_rom.RANKLESS_TYPE and rom[lance + 0x1D] == build_rom.RANKLESS_ICON,
          "rankless item was not patched")
    icon = build_rom.ITEM_ICONS + build_rom.RANKLESS_ICON * 128
    check(rom[icon:icon + 128] != base[icon:icon + 128], "rankless icon was not written")
    check(mech["teleporters"] == [{"rom_chapter": 0, "ax": 6, "ay": 9, "bx": 13, "by": 9}], "teleporters")
    check(len(mech["push_blocks"]) == 1 and len(mech["pressure_plates"]) == 1
          and len(mech["destructibles"]) == 1, "map features missing from hooks.json")
    check(mech["intercepts"] == [] and not any(h["kind"] == "proc" for h in hooks["custom_hooks"]),
          "a project without stopOnEntry must keep the vanilla player phase")
    for _, slot, function in build_rom.INTERCEPT_HOOKS:
        check(rom[slot:slot + 4] == struct.pack("<I", GBA + function + 1), "player phase was patched")
    check(mech["footprints"] == [] and not any(h["kind"] == "footprint" for h in hooks["custom_hooks"]),
          "a project without multi-tile units must keep the vanilla unit map and movement")
    for offset, vanilla in footprint_sites():
        check(rom[offset:offset + len(vanilla)] == vanilla, f"vanilla code at {offset:#x} was patched")
    passed("ROM: hooks injected, data patched, hooks.json updated, deterministic, BPS round trip")
    return out / "MyHack.gba"


def test_intercept_build(base_rom):
    """The demo project with its ambush area marked stopOnEntry."""
    project = WORK / "intercept-project"
    shutil.rmtree(project, ignore_errors=True)
    shutil.copytree(ROOT / "project", project)
    path = project / "chapters/ch01.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    area = next(t for t in data["triggers"] if t["type"] == "area")
    area["stopOnEntry"] = True
    path.write_text(json.dumps(data), encoding="utf-8")
    out = WORK / "intercept-build"
    run([sys.executable, ROOT / "tools/build_rom.py", "--base-rom", base_rom, "--project", project,
         "--out", out], 120)
    rom = (out / "MyHack.gba").read_bytes()
    hooks = json.loads((out / "hooks.json").read_text(encoding="utf-8"))
    x1, y1, x2, y2 = area["rect"]
    check(hooks["mechanics"]["intercepts"] ==
          [{"rom_chapter": 0, "x1": x1, "y1": y1, "x2": x2, "y2": y2, "flag": data["flags"][area["flag"]]}],
          f"intercept table: {hooks['mechanics']['intercepts']}")
    procs = {h["name"]: h for h in hooks["custom_hooks"] if h["kind"] == "proc"}
    check(set(procs) == {name for name, *_ in build_rom.INTERCEPT_HOOKS}, f"proc hooks: {set(procs)}")
    for hook in procs.values():
        offset = hook["address"] - GBA
        check(rom[offset:offset + 4] == struct.pack("<I", hook["target"]), f"bad hook {hook['name']}")
    check(apply_bps_matches(base_rom, out), "BPS does not reproduce the intercept ROM")
    passed("ROM: stopOnEntry triggers are packed and the player phase hooks recorded")
    return out / "MyHack.gba"


def footprint_sites():
    sites = [*((o, v) for _, o, v in build_rom.FOOTPRINT_HOOKS),
             *((o, v) for o, v, _ in build_rom.FOOTPRINT_RANGE_SITES)]
    return [(offset, bytes.fromhex(vanilla)) for offset, vanilla in sites]


GIANT, WAGON = 0x81, 3  # character ids
MOVEMENT_MAP, TARGET_LIST, TARGET_COUNT = 0x0202E4E0, 0x0203DDEC, 0x0203E0EC


def test_footprint_build(base_rom, name="footprint", sprite=False):
    """The demo project with a 2x2 enemy and a 2x1 player wagon.

    `sprite` gives the 2x2 enemy's class a new 64x64 map sprite.
    """
    project = WORK / f"{name}-project"
    shutil.rmtree(project, ignore_errors=True)
    shutil.copytree(ROOT / "project", project)

    def edit(name, change):
        path = project / name
        data = json.loads(path.read_text(encoding="utf-8"))
        change(data)
        path.write_text(json.dumps(data), encoding="utf-8")

    edit("items.json", lambda d: d["items"].update(javelin={"id": 28}))
    edit("units.json", lambda d: d["units"].update(
        seth={"character": 2, "class": 7, "level": 1, "portrait": 4, "items": ["javelin"]},
        giant={"character": GIANT, "class": 63, "level": 1, "items": ["iron_axe"], "ai": [0, 3, 0, 0],
               "footprint": [2, 2]},
        wagon={"character": WAGON, "class": 7, "level": 1, "items": ["iron_lance"], "footprint": [2, 1]}))

    def chapter(d):
        d["triggers"] = []
        d["units"]["player"] = [{"unit": "eirika", "x": 2, "y": 8}, {"unit": "seth", "x": 7, "y": 8},
                                {"unit": "wagon", "x": 1, "y": 6}]
        d["waves"]["giants"] = [{"unit": "giant", "x": 5, "y": 6}]
        d["scripts"]["opening"] = [{"load": "player"}, {"load": "giants"}]

    edit("chapters/ch01.json", chapter)
    if sprite:
        rom = Path(base_rom).read_bytes()
        palette = [struct.unpack_from("<H", rom, 0x59EE20 + 2 * i)[0] for i in range(16)]
        (project / "sprites").mkdir(exist_ok=True)
        (project / "sprites/s_107.png").write_bytes(
            build_rom.fe8_gfx.encode_indexed_png(64, 192, giant_sheet(4), palette))
        (project / "sprites.json").write_text(json.dumps(
            {"format": 1, "sprites": {"107": {"name": "Colossus", "size": 4, "file": "sprites/s_107.png"}}}))
        (project / "classes.json").write_text(json.dumps(
            {"format": 1, "classes": {"63": {"spriteId": 107}}}))
    out = WORK / f"{name}-build"
    run([sys.executable, ROOT / "tools/build_rom.py", "--base-rom", base_rom, "--project", project,
         "--out", out], 120)
    rom = (out / "MyHack.gba").read_bytes()
    hooks = json.loads((out / "hooks.json").read_text(encoding="utf-8"))
    check(hooks["mechanics"]["footprints"] ==
          [{"character": WAGON, "class": 7, "width": 2, "height": 1},
           {"character": GIANT, "class": 63, "width": 2, "height": 2}],
          f"footprint table: {hooks['mechanics']['footprints']}")
    found = [h for h in hooks["custom_hooks"] if h["kind"] == "footprint"]
    check(len(found) == len(footprint_sites()), f"footprint hooks: {found}")
    for offset, vanilla in footprint_sites():
        check(rom[offset:offset + len(vanilla)] != vanilla, f"no hook at {offset:#x}")
    check(apply_bps_matches(base_rom, out), "BPS does not reproduce the footprint ROM")
    passed("ROM: footprints are packed and the unit map, movement, target and range hooks recorded")
    return out / "MyHack.gba"


def boot_footprint(rom):
    emu = Game(rom)
    for i in range(300):
        if emu.read(test_rom.MAP_SIZE, 2) == 15:
            break
        emu.tap(START if i < 6 else A, 60)
    emu.advance_until(lambda: emu.cursor() == (2, 8), "the first player phase")
    emu.wait(200)
    return emu


def screen(emu, name):
    emu.shot(name)
    data = (test_rom.TEST / f"{name}.ppm").read_bytes()
    return data.split(b"\n", 3)[3]


def test_giant_mgba(rom, control, base_rom):
    """`control` is the same project without the giant sprite."""
    built = json.loads((rom.parent / "hooks.json").read_text(encoding="utf-8"))
    check([(g["sprite"], g["size"]) for g in built["mechanics"]["giants"]] == [(107, 4)], "giant table")
    check([h["name"] for h in built["custom_hooks"] if h["kind"] == "giant"] == ["Hook_PutUnitSpritesOam"],
          "no OAM hook")
    plain = json.loads((control.parent / "hooks.json").read_text(encoding="utf-8"))
    offset = build_rom.GIANT_HOOK[1]
    check(plain["mechanics"]["giants"] == []
          and control.read_bytes()[offset:offset + 8] == Path(base_rom).read_bytes()[offset:offset + 8],
          "a project without giant sprites must keep the vanilla sprite routine")
    check(apply_bps_matches(base_rom, rom.parent), "BPS does not reproduce the giant ROM")
    gfx = build_rom.fe8_gfx
    base = Path(base_rom).read_bytes()
    palette = [struct.unpack_from("<H", base, 0x59EE20 + 2 * i)[0] for i in range(16)]
    frames = gfx.pack_map_sprite(gfx.encode_indexed_png(64, 192, giant_sheet(4), palette), 4,
                                 palette)["giant_frames"]
    passed("ROM: the giant sprite table and OAM hook are only built when a sprite is giant")

    def objects(emu):
        found = []
        for i in range(128):
            a0, a1, a2 = (emu.read(0x07000000 + 8 * i + 2 * k, 2) for k in range(3))
            if a0 & 0x300 != 0x200 and not 160 <= a0 & 0xFF < 192:
                found.append((a0, a1, a2))
        return found

    def giant_objects(emu):
        return [o for o in objects(emu) if o[2] & 0x3FF >= 0x180 and o[2] >> 12 == 0xD
                and o[0] >> 14 == 0 and o[1] >> 14 == 2]

    def verify(emu, when):
        found = giant_objects(emu)
        check(len(found) == 4, f"{when}: {len(found)} giant OAM entries")
        camera_x, camera_y = emu.read(0x0202BCBC, 2), emu.read(0x0202BCBE, 2)
        # Anchor (5, 6), 2x2 footprint: 64x64 centred on it, standing on its bottom edge.
        left, top = 5 * 16 - camera_x - 16, 6 * 16 - camera_y - 32
        pieces = {((a1 & 0x1FF) - left, (a0 & 0xFF) - top): a2 & 0x3FF for a0, a1, a2 in found}
        check(set(pieces) == {(0, 0), (32, 0), (0, 32), (32, 32)}, f"{when}: offsets {sorted(pieces)}")
        loaded = b""
        for spot in ((0, 0), (32, 0), (0, 32), (32, 32)):
            for row in range(4):
                address = 0x06010000 + (pieces[spot] + 32 * row) * 32
                loaded += b"".join(struct.pack("<I", emu.read(address + 4 * i, 4)) for i in range(32))
        check(loaded in frames, f"{when}: OBJ VRAM does not hold a frame of the sprite")
        return frames.index(loaded), sorted(pieces.values()), (left, top)

    # One emulator at a time: each one rebuilds the probe.
    other = boot_footprint(control)
    try:
        theirs = screen(other, "giant-control")
    finally:
        other.close()
    emu = boot_footprint(rom)
    try:
        frame, tiles, (left, top) = verify(emu, "start")
        seen = {frame}
        # Nothing outside the boss changes: compare with the same moment of the control.
        mine = screen(emu, "giant-start")
        different = [(i % 240, i // 240) for i in range(240 * 160)
                     if mine[3 * i:3 * i + 3] != theirs[3 * i:3 * i + 3]]
        outside = [p for p in different if not (left <= p[0] < left + 64 and top <= p[1] < top + 64)]
        check(different, "the giant sprite is not on screen")
        check(not outside, f"{len(outside)} pixels changed outside the giant, e.g. {outside[:5]}")
        passed("mGBA: a 64x64 sprite reaches OBJ VRAM and OAM over its 2x2 footprint, enemy palette, "
               "with no other pixel changed")
        for _ in range(12):
            emu.wait(9)
            seen.add(verify(emu, "animating")[0])
        check(seen == {0, 1, 2}, f"animation frames seen: {seen}")
        passed("mGBA: the giant sprite cycles through its three standing frames")

        # Something else (an effect, a portrait) writes over one of its tiles.
        _, tiles, _ = verify(emu, "before")
        emu.command(f"write16 {0x06010000 + tiles[0] * 32} 30583")
        emu.wait(8)
        _, moved, _ = verify(emu, "after another writer")
        check(tiles[0] not in moved and emu.read(0x06010000 + tiles[0] * 32, 2) == 30583,
              "the giant overwrote tiles that someone else took")
        emu.shot("giant-moved")
        passed("mGBA: OBJ tiles taken by someone else are left alone and the sprite moves on")

        # Scroll the map, open and close a menu, and come back.
        emu.move_cursor(14, 9)
        emu.wait(30)
        emu.move_cursor(2, 8)
        emu.wait(30)
        emu.tap(A, 40)
        emu.tap(B, 40)
        emu.wait(30)
        verify(emu, "after scrolling and a menu")
        emu.shot("giant-end")
        passed("mGBA: the giant sprite survives scrolling and menus")
    finally:
        emu.close()


def test_footprint_mgba(rom):
    emu = Game(rom)
    try:
        for i in range(300):
            if emu.read(test_rom.MAP_SIZE, 2) == 15:
                break
            emu.tap(START if i < 6 else A, 60)
        check(emu.read(test_rom.MAP_SIZE, 2) == 15, "custom map did not load")
        emu.advance_until(lambda: emu.cursor() == (2, 8), "the first player phase")
        emu.wait(200)
        emu.shot("foot-start")
        giant = emu.unit(test_rom.RED, GIANT)
        seth = emu.unit(test_rom.BLUE, 2)
        wagon = emu.unit(test_rom.BLUE, WAGON)
        giant_id, wagon_id = emu.read(giant + 0x0B), emu.read(wagon + 0x0B)

        def unit_map(x, y):
            return emu.tile(0x0202E4D8, x, y, 1)

        def reach(x, y):
            return emu.tile(MOVEMENT_MAP, x, y, 1)

        covered = [(5, 6), (6, 6), (5, 7), (6, 7)]
        check(all(unit_map(*t) == giant_id for t in covered), f"2x2: {[unit_map(*t) for t in covered]}")
        check(all(unit_map(*t) == 0 for t in ((4, 6), (7, 6), (5, 5), (5, 8), (7, 7))), "2x2 spills over")
        check(unit_map(1, 6) == wagon_id and unit_map(2, 6) == wagon_id and unit_map(3, 6) == 0, "2x1")
        passed("mGBA: a 2x2 and a 2x1 unit stamp every covered tile of the unit map")
        emu.command("save")

        # -- an ally of the player cannot move onto or through any covered tile --
        emu.move_cursor(7, 8)
        emu.tap(A, 60)
        check(all(reach(*t) >= 0x80 for t in covered), f"Seth can enter: {[reach(*t) for t in covered]}")
        check(reach(7, 7) < 0x80 and reach(6, 8) < 0x80, "Seth cannot reach the tiles beside the giant")
        emu.shot("foot-seth-range")

        # -- the wagon only reaches anchors where both of its tiles fit --
        emu.command("load")
        emu.move_cursor(2, 6)  # not its anchor
        emu.tap(A, 60)
        check(emu.read(emu.read(emu.ACTIVE, 4) + 0x0B) == wagon_id, "a covered tile did not select the unit")
        check(reach(1, 6) == 0 and reach(2, 6) < 0x80, "the wagon cannot shift onto its own tile")
        for tile, why in (((4, 6), "overlaps the giant"), ((4, 7), "overlaps the giant"),
                          ((6, 8), "overlaps Seth"), ((14, 6), "leaves the map")):
            check(reach(*tile) >= 0x80, f"wagon anchor {tile} {why} but is reachable")
        check(reach(3, 6) < 0x80, "the wagon cannot stop just short of the giant")
        emu.shot("foot-wagon-range")
        passed("mGBA: the footprint blocks other units and limits where a multi-tile unit can move")

        # -- attack from beside a non-anchor tile, with a 1-2 range weapon --
        emu.command("load")
        hp = emu.read(giant + 0x13)
        emu.move_cursor(7, 8)
        emu.tap(A, 40)
        emu.move_cursor(7, 7)
        emu.tap(A, 90)
        emu.tap(A, 40)   # Attack
        emu.tap(A, 60)   # the javelin
        count = emu.read(TARGET_COUNT, 4)
        entry = [emu.read(TARGET_LIST + i) for i in range(3)]
        check(count == 1, f"the 2x2 unit is listed {count} times")
        check(entry == [6, 7, giant_id], f"target entry: {entry}")
        check(emu.read(emu.TARGET + 0x0B) == giant_id, "no forecast against the giant")
        check(emu.read(emu.TARGET + 0x52) == 1, "the adjacent giant cannot counter: range is wrong")
        emu.shot("foot-forecast")
        passed("mGBA: an adjacent unit sees the 2x2 unit exactly once, at range 1")
        emu.tap(A, 60)   # confirm the target
        emu.advance_until(lambda: emu.read(seth + 0x0C, 4) & 2, "the end of the attack")
        emu.wait(600)
        emu.shot("foot-after")
        uses = emu.read(seth + 0x1E, 2) >> 8
        check(uses < 20, "Seth never struck")
        emu.wait(300)
        # A dead enemy's slot is cleared (or its HP is 0).
        survived = emu.read(giant, 4) != 0 and emu.read(giant + 0x13) > 0
        stamps = [unit_map(*t) for t in covered]
        if survived:
            check(emu.read(giant + 0x13) <= hp, "giant gained HP")
            check(stamps == [giant_id] * 4, f"the footprint was lost after combat: {stamps}")
            check((emu.read(giant + 0x10), emu.read(giant + 0x11)) == (5, 6), "the anchor moved")
        else:
            check(stamps == [0] * 4, f"a dead giant still occupies tiles: {stamps}")
        check(unit_map(7, 7) == emu.read(seth + 0x0B), "unit map not updated")
        passed("mGBA: the 2x2 unit can be attacked cleanly from beside a non-anchor tile")
    finally:
        emu.close()


def apply_bps_matches(base_rom, out):
    return test_rom.apply_bps(Path(base_rom).read_bytes(),
                              (out / "MyHack.bps").read_bytes()) == (out / "MyHack.gba").read_bytes()


def test_intercept_mgba(rom):
    """Seth, mounted, is ordered along the road from (1,8) to (9,8), through the area at x = 7."""
    emu = Game(rom)
    try:
        for i in range(300):
            if emu.read(test_rom.MAP_SIZE, 2) == 15:
                break
            emu.tap(START if i < 6 else A, 60)
        check(emu.read(test_rom.MAP_SIZE, 2) == 15, "custom map did not load")
        emu.advance_until(lambda: emu.cursor() == (2, 8), "the first player phase")
        emu.wait(200)
        seth = emu.unit(test_rom.BLUE, 2)
        check(emu.enemies() == [], "map must start without enemies")
        emu.command("save")

        # A move that stays outside the area is vanilla: the menu waits for input.
        emu.move_cursor(1, 8)
        emu.tap(A, 40)
        emu.move_cursor(5, 8)
        emu.tap(A, 90)
        emu.wait(300)
        check(not emu.read(seth + 0x0C, 4) & 2 and emu.enemies() == [], "a move outside the area ended the turn")
        emu.tap(UP, 12)   # Wait
        emu.tap(A, 90)
        check(emu.read(seth + 0x0C, 4) & 2 and emu.position(2) == (5, 8), f"vanilla wait: {emu.position(2)}")
        passed("mGBA: a move outside a stopOnEntry area opens the unit menu as usual")

        emu.command("load")
        emu.move_cursor(1, 8)
        emu.tap(A, 40)
        emu.move_cursor(9, 8)
        emu.tap(A, 0)
        # No further input: with a unit menu open the AREA event could not run.
        for _ in range(60):
            if len(emu.enemies()) == 3:
                break
            emu.wait(30)
        emu.shot("mech-intercept")
        check(len(emu.enemies()) == 3, "the AREA script did not fire on its own")
        check(emu.position(2) == (7, 8), f"Seth stopped at {emu.position(2)}, not the entry tile")
        emu.advance_until(lambda: b"ambush" in emu.message(), "the ambush dialogue")
        # The turn is closed once the event ends. Seth could Canto after any other action.
        emu.advance_until(lambda: emu.read(seth + 0x0C, 4) & 2, "the end of Seth's turn")
        emu.wait(120)
        check(emu.position(2) == (7, 8), f"Seth moved on to {emu.position(2)}")
        check(emu.tile(0x0202E4D8, 7, 8, 1) == emu.read(seth + 0x0B)
              and emu.tile(0x0202E4D8, 9, 8, 1) == 0, "unit map not updated")
        emu.shot("mech-intercept-after")
        passed("mGBA: walking past a stopOnEntry area stops on its entry tile, ends the turn and fires it")
    finally:
        emu.close()


class Game(test_rom.Emulator):
    TRAPS, TARGET, ACTIVE = 0x0203A614, 0x0203A56C, 0x03004E50

    def traps(self):
        found = []
        for i in range(64):
            trap = self.TRAPS + 8 * i
            kind = self.read(trap + 2)
            if not kind:
                break
            found.append((kind, self.read(trap), self.read(trap + 1), self.read(trap + 3)))
        return found

    def tile_address(self, pointer, x, y, width=1):
        """Address of [y][x] in the map whose row table pointer is stored at `pointer`."""
        return self.read(self.read(pointer, 4) + 4 * y, 4) + width * x

    def tile(self, pointer, x, y, width):
        return self.read(self.tile_address(pointer, x, y, width), width)

    def terrain(self, x, y):
        return self.tile(0x0202E4DC, x, y, 1)

    def base_tile(self, x, y):
        return self.tile(0x0859A9D4, x, y, 2)

    def unit(self, array, character):
        for i in range(16):
            unit = array + i * test_rom.UNIT_SIZE
            if self.read(unit, 4) and self.read(self.read(unit, 4) + 4) == character:
                return unit
        return None

    def position(self, character, array=test_rom.BLUE):
        unit = self.unit(array, character)
        return unit and (self.read(unit + 0x10), self.read(unit + 0x11))

    def command_menu(self, start, end, up):
        """Move the unit at start to end and pick the entry `up` presses above the top."""
        self.move_cursor(*start)
        self.tap(A, 40)
        self.move_cursor(*end)
        self.tap(A, 90)
        for _ in range(up):
            self.tap(UP, 12)
        self.tap(A, 90)

    def forecasts(self, start, end):
        """Attack from `end`; returns {target position: (canCounter, weapon)} of the forecasts."""
        self.move_cursor(*start)
        self.tap(A, 40)
        self.move_cursor(*end)
        self.tap(A, 90)
        self.tap(A, 40)   # Attack
        self.tap(A, 60)   # the equipped weapon
        seen = {}
        for _ in range(3):
            seen[(self.read(self.TARGET + 0x10), self.read(self.TARGET + 0x11))] = (
                self.read(self.TARGET + 0x52), self.read(self.TARGET + 0x48, 2) & 0xFF)
            self.tap(RIGHT, 40)
        return seen


def test_mgba(rom):
    emu = Game(rom)
    try:
        for i in range(300):
            if emu.read(test_rom.MAP_SIZE, 2) == 15:
                break
            emu.tap(START if i < 6 else A, 60)
        check(emu.read(test_rom.MAP_SIZE, 2) == 15, "custom map did not load")
        emu.advance_until(lambda: emu.cursor() == (2, 8), "the first player phase")
        emu.wait(200)
        emu.shot("mech-start")
        traps = emu.traps()
        check((0x42, 3, 8, 0) in traps, f"push block was not registered: {traps}")
        check(any(t[:3] == (2, 2, 3) for t in traps), f"destructible obstacle has no HP record: {traps}")
        check(emu.terrain(2, 3) == build_rom.TERRAIN_SNAG, "destructible tile is missing")
        check(len(emu.enemies()) == 2, f"guards: {emu.enemies()}")
        emu.command("save")

        # -- inventory-gated retaliation (forecast) and the rankless weapon --
        emu.move_cursor(6, 6)
        emu.tap(A, 40)
        emu.move_cursor(9, 6)
        emu.tap(A, 90)
        emu.tap(A, 40)
        emu.tap(A, 60)
        seen = {}
        for _ in range(3):
            seen[(emu.read(emu.TARGET + 0x10), emu.read(emu.TARGET + 0x11))] = emu.read(emu.TARGET + 0x52)
            emu.tap(RIGHT, 40)
        check(seen == {(9, 5): 0, (10, 6): 1}, f"counter gating forecast: {seen}")
        emu.shot("mech-forecast")
        passed("mGBA: an axe-only defender cannot counter; one carrying a sword can")

        # Eirika (a lord with no lance rank) attacks with the rankless lance, animations on.
        emu.command("load")
        eirika = emu.unit(test_rom.BLUE, 1)
        ranks = [emu.read(eirika + 0x28 + i) for i in range(0x10)]
        enemy = emu.unit(test_rom.RED, 0x80)
        hp = emu.read(enemy + 0x13)
        for i in range(8):  # bring the axe guard next to Eirika
            unit = test_rom.RED + i * test_rom.UNIT_SIZE
            if unit == enemy:
                emu.command(f"write {unit + 0x10} 2")
                emu.command(f"write {unit + 0x11} 7")
        emu.command(f"write {emu.tile_address(0x0202E4D8, 9, 5)} 0")
        emu.command(f"write {emu.tile_address(0x0202E4D8, 2, 7)} {emu.read(enemy + 0x0B)}")
        forecast = emu.forecasts((2, 8), (2, 8))
        check(forecast.get((2, 7), (None,))[0] == 0, f"rankless forecast: {forecast}")
        weapon = emu.read(0x0203A4EC + 0x48, 2) & 0xFF
        check(weapon == 20, f"Eirika did not equip the rankless lance (item {weapon})")
        uses = emu.read(eirika + 0x1E, 2) >> 8
        for _ in range(12):
            emu.tap(A, 90)
            if emu.read(eirika + 0x0C, 4) & 2:  # has acted
                break
        emu.wait(600)
        check(emu.read(eirika + 0x0C, 4) & 2, "the attack did not finish")
        check(emu.read(eirika + 0x1E, 2) >> 8 < uses or emu.read(enemy + 0x13) < hp,
              "the rankless weapon never struck or lost a use")
        after = [emu.read(eirika + 0x28 + i) for i in range(0x10)]
        check(after == ranks, f"weapon exp changed: {ranks} -> {after}")
        emu.shot("mech-rankless")
        passed("mGBA: a rankless weapon is usable without rank and gains no weapon exp")

        # -- teleporter --
        emu.command("load")
        emu.command_menu((6, 6), (6, 9), 2)  # Item, Portal, Wait
        emu.wait(120)
        check(emu.position(2) == (13, 9), f"Portal left Seth at {emu.position(2)}")
        check(emu.tile(0x0202E4D8, 13, 9, 1) != 0 and emu.tile(0x0202E4D8, 6, 9, 1) == 0, "unit map not updated")
        emu.shot("mech-warp")
        passed("mGBA: the Portal command moves the unit to the paired teleporter tile")

        # -- pushable block and pressure plate --
        emu.command("load")
        floor = emu.base_tile(4, 8)
        block = emu.base_tile(3, 8)
        emu.command_menu((2, 8), (2, 8), 2)  # Item, Push E, Wait
        emu.advance_until(lambda: len(emu.enemies()) == 3, "the pressure-plate event")
        emu.wait(120)
        check((0x42, 4, 8, 0) in emu.traps(), f"block did not move: {emu.traps()}")
        check(emu.base_tile(4, 8) == block and emu.base_tile(3, 8) != block, "block tile did not move")
        check(emu.terrain(3, 8) != emu.terrain(4, 8), "block terrain did not move")
        check(floor != block and (0x80, 0, 6) in emu.enemies(), f"plate script: {emu.enemies()}")
        emu.shot("mech-push")
        passed("mGBA: Push moves the block and terrain, and the pressure plate fires its event")

        # Soft reset and Resume: the moved block comes back from the suspend save.
        emu.command(f"run {A | B | SELECT | START} 8")
        emu.wait(200)
        check(emu.read(test_rom.MAP_SIZE, 2) != 15, "soft reset did not clear the map")
        for i in range(60):
            if emu.read(test_rom.MAP_SIZE, 2) == 15:
                break
            emu.tap(START if i < 3 else A, 60)
        emu.wait(200)
        check((0x42, 4, 8, 0) in emu.traps(), f"block was lost on resume: {emu.traps()}")
        check(emu.base_tile(4, 8) == block and emu.base_tile(3, 8) != block, "block tile wrong after resume")
        check(emu.terrain(4, 8) != emu.terrain(3, 8), "block terrain wrong after resume")
        emu.shot("mech-resume")
        passed("mGBA: the pushed block survives a reset and Resume")

        # -- destructible obstacle --
        emu.command("load")
        breaker = emu.unit(test_rom.BLUE, 3)
        trap = next(i for i, t in enumerate(emu.traps()) if t[:3] == (2, 2, 3))
        health = emu.TRAPS + 8 * trap + 3
        check(emu.read(health) == 20, "a snag has 20 HP")
        emu.command(f"write {health} 1")
        emu.move_cursor(1, 3)
        emu.tap(A, 40)
        emu.tap(A, 90)
        for _ in range(8):
            emu.tap(A, 90)
            if emu.read(breaker + 0x0C, 4) & 2:
                break
        emu.wait(600)
        emu.shot("mech-broken")
        check(emu.terrain(2, 3) != build_rom.TERRAIN_SNAG, "the obstacle did not break")
        emu.shot("mech-broken")
        passed("mGBA: a destructible obstacle can be attacked and breaks")
    finally:
        emu.close()


def main():
    base_rom = os.environ.get("FE8_US_ROM") or build_rom.DEFAULT_BASE_ROM
    WORK.mkdir(parents=True, exist_ok=True)
    try:
        test_giant_assets(base_rom)
        test_host()
        test_thumb()
        rom = test_rom_build(base_rom)
        test_rom.TEST = WORK
        test_mgba(rom)
        test_intercept_mgba(test_intercept_build(base_rom))
        test_footprint_mgba(test_footprint_build(base_rom))
        test_giant_mgba(test_footprint_build(base_rom, "giant", sprite=True),
                        test_footprint_build(base_rom, "giant-control"), base_rom)
    except (AssertionError, build_rom.BuildError, subprocess.TimeoutExpired) as error:
        print(f"FAIL  {error}", file=sys.stderr)
        return 1
    print("all mechanics tests passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
