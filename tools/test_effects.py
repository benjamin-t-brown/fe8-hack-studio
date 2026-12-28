#!/usr/bin/env python3
"""Live libmgba check of customized spell and map effects: python tools/test_effects.py

Exports the vanilla warp circle, Fire background and Fire hit flash into
build/test/effects, edits pixels, palette, durations, impact frame, blend and
sound, builds, then plays them in mGBA: the Portal command (warp) and a mage
attacking with Fire. The edited tiles and palette must reach VRAM/PAL RAM, the
screen must show the painted colour, and the game must carry on normally
afterwards. The Fire cast ends as late as it may (CAST_MARGIN before the impact),
and from the impact on the battle tilemap must only hold hit flash frames.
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
import fe8_effects
import fe8_gfx

WORK = test_rom.ROOT / "build" / "test" / "effects"
BG_TILES = 0x06002000  # BG char 0x100 (warp) == banim spell background tiles
BG_PALETTE = {"warp": 0x050000A0, "fire": 0x05000020, "fire-hit": 0x05000020}
MAGENTA = (255, 0, 255)


def customize(directory, block, edit):
    """Paint an 8px-aligned block (colour 15, now magenta) into every frame and edit effect.json."""
    info = json.loads((directory / "effect.json").read_text(encoding="utf-8"))
    width, height, pixels, colours = fe8_banim._indexed_pixels((directory / "sheet.png").read_bytes())
    frame_w, frame_h = info["frameWidth"], info["frameHeight"]
    left, top, w, h = block
    for n in range((width // frame_w) * (height // frame_h)):
        x0, y0 = n % info["columns"] * frame_w + left, n // info["columns"] * frame_h + top
        for y in range(y0, y0 + h):
            pixels[y * width + x0:y * width + x0 + w] = bytes([15]) * w
    colours[15] = MAGENTA
    (directory / "sheet.png").write_bytes(fe8_banim.encode_indexed_png(width, height, pixels, colours))
    edit(info)
    fe8_effects.save_info(directory, info)


def make_project(base_rom):
    test_mechanics.WORK = WORK
    project = test_mechanics.make_project()
    data = open(base_rom, "rb").read()
    for template in ("warp", "fire", "fire-hit"):
        fe8_effects.export_effect(data, template, project / "effects" / template, target=template)

    def warp(info):
        for steps in info["sequences"].values():
            for step in steps:
                step["duration"] = 8
        info.update(blend={"mode": "opaque"}, sfx={"start": 0xF1, "end": None})

    def fire(info):
        for step in info["sequences"]["cast"]:
            step["duration"] = 6
        # 72 tick cast; 66 ticks of steps before the impact step: the earliest impact allowed.
        info.update(blend={"mode": "alpha", "eva": 16, "evb": 6},
                    hitDelay=72 - 66 + fe8_effects.CAST_MARGIN,
                    sfx={"start": 0xF1, "hit": 0xF8, "hitElfire": 0xF7})

    def flash(info):
        for i, step in enumerate(info["sequences"]["hit"]):
            step["duration"] = 2 if i < 10 else 1  # 31 ticks, the longest allowed
        info.update(blend={"mode": "alpha", "eva": 16, "evb": 8})

    customize(project / "effects" / "warp", (8, 16, 16, 16), warp)
    customize(project / "effects" / "fire", (88, 40, 64, 32), fire)
    customize(project / "effects" / "fire-hit", (88, 80, 64, 32), flash)

    def edit(name, change):
        path = project / name
        content = json.loads(path.read_text(encoding="utf-8"))
        change(content)
        path.write_text(json.dumps(content), encoding="utf-8")

    edit("items.json", lambda d: d["items"].update(fire={"id": 0x38}))
    edit("units.json", lambda d: d["units"].update(
        mage={"character": 0x0C, "class": 0x25, "level": 10, "items": ["fire"]}))

    def chapter(d):
        d["map"].pop("destructibles")
        d["units"]["player"][2] = {"unit": "mage", "x": 1, "y": 3}

    edit("chapters/ch01.json", chapter)
    return project


def screenshot(emu, name):
    """Save the screen as PNG; return the number of magenta-tinted pixels."""
    emu.shot(name)
    with open(WORK / f"{name}.ppm", "rb") as file:
        _, size, _, body = file.read().split(b"\n", 3)
    width, height = map(int, size.split())
    body = body[:width * height * 3]
    rgba = b"".join(body[i:i + 3] + b"\xff" for i in range(0, len(body), 3))
    (WORK / f"{name}.png").write_bytes(fe8_gfx.encode_png(width, height, rgba))
    return sum(body[i] > 230 and body[i + 2] > 230 and body[i + 1] < 160 for i in range(0, len(body), 3))


class Watch:
    """Detects one effect in video memory."""

    def __init__(self, emu, directory, template):
        effect = fe8_effects.load_effect(directory)
        self.emu, self.name = emu, template
        self.images, self.maps = fe8_effects.compile_effect(effect)
        self.palette = struct.pack("<16H", *effect["palette"])
        # A few words that tell the tile sets apart, read before the full comparison.
        first = self.images[0]
        if all(image == first for image in self.images):
            self.probes = [next(i for i in range(32, len(first), 4) if any(first[i:i + 4]))]
        else:
            self.probes = list(range(32, 32 * 96, 32 * 5 + 4))
        self.seen, self.best, self.shots = 0, 0, 0
        self.verified = set()

    def block(self, address, size):
        return b"".join(self.emu.read(address + i, 4).to_bytes(4, "little") for i in range(0, size, 4))

    def uploaded(self):
        """Index of the frame whose tiles and palette are in video memory, else None."""
        words = {i: self.emu.read(BG_TILES + i, 4).to_bytes(4, "little") for i in self.probes}
        found = next((n for n, image in enumerate(self.images)
                      if all(image[i:i + 4] == word for i, word in words.items())), None)
        if found is None or self.block(BG_PALETTE[self.name], 32) != self.palette:
            return None
        return found

    def sample(self):
        frame = self.uploaded()
        if frame is None:
            return None
        image = self.images[frame]
        if image not in self.verified:
            check(self.block(BG_TILES, len(image)) == image, f"{self.name}: VRAM tiles are corrupted")
            self.verified.add(image)
        self.seen += 1
        count = screenshot(self.emu, f"{self.name}-{self.shots:02d}")
        self.shots = min(self.shots + 1, 40)
        self.best = max(self.best, count)
        return frame

    def tilemap(self):
        """The visible 30x20 entries of BG1 as tile numbers relative to the effect's tiles."""
        base = 0x06000000 + (self.emu.read(0x0400000A, 2) >> 8 & 31) * 0x800
        raw = self.block(base, 20 * 64)
        return [(struct.unpack_from("<H", raw, y * 64 + x * 2)[0]) for y in range(20) for x in range(30)]

    def result(self):
        check(self.verified, f"the custom {self.name} tiles and palette never reached video memory")
        check(self.best >= 100, f"{self.name}: the painted block was not visible ({self.best} pixels)")
        passed(f"mGBA: custom {self.name} effect uploaded intact and drawn "
               f"({self.best} painted pixels; build/test/effects/{self.name}-*.png)")


def shape(entries):
    """VRAM tilemap entries as tile numbers of a compiled map (tile base 0x100, no palette bits)."""
    return tuple((e & 0x3FF) - 0x100 if e & 0x3FF >= 0x100 else 0 for e in entries)


def play(rom, project):
    test_rom.TEST = WORK
    emu = test_mechanics.Game(rom)
    emu.deadline = time.monotonic() + 420
    try:
        for i in range(300):
            if emu.read(MAP_SIZE, 2) == 15:
                break
            emu.tap(START if i < 6 else A, 60)
        check(emu.read(MAP_SIZE, 2) == 15, "custom map did not load")
        emu.advance_until(lambda: emu.cursor() == (2, 8), "the first player phase")
        emu.wait(200)
        emu.command("save")

        # -- map effect: Portal warp out and in --
        warp = Watch(emu, project / "effects" / "warp", "warp")
        emu.move_cursor(6, 6)
        emu.tap(A, 40)
        emu.move_cursor(6, 9)
        emu.tap(A, 90)
        for _ in range(2):
            emu.tap(test_rom.UP, 12)
        emu.tap(A, 2)
        for _ in range(60):
            emu.wait(6)
            warp.sample()
        emu.wait(120)
        warp.result()
        check(emu.position(2) == (13, 9), f"Portal left Seth at {emu.position(2)}")
        screenshot(emu, "warp-after")
        passed("mGBA: warp-out and warp-in finished and the unit arrived")

        # -- battle effect: a mage attacks with Fire --
        emu.command("load")
        fire = Watch(emu, project / "effects" / "fire", "fire")
        hit = Watch(emu, project / "effects" / "fire-hit", "fire-hit")
        hit_maps = {tuple(e & 0x3FF for e in m) for m in hit.maps}
        hit_maps |= {tuple(m[y * 30 + 29 - x] for y in range(20) for x in range(30)) for m in hit_maps}
        strangers, matched, blends = [], 0, set()
        enemy = emu.unit(test_rom.RED, 0x80)
        hp = emu.read(enemy + 0x13)
        emu.command(f"write {enemy + 0x10} 1")
        emu.command(f"write {enemy + 0x11} 4")
        emu.command(f"write {emu.tile_address(0x0202E4D8, 9, 5)} 0")
        emu.command(f"write {emu.tile_address(0x0202E4D8, 1, 4)} {emu.read(enemy + 0x0B)}")
        mage = emu.unit(test_rom.BLUE, 0x0C)
        emu.move_cursor(1, 3)
        emu.tap(A, 40)
        emu.tap(A, 90)
        emu.tap(A, 40)  # Attack
        emu.tap(A, 40)  # Fire
        emu.tap(A, 2)   # target
        for tick in range(1200):
            emu.wait(1)
            if not hit.seen:
                fire.sample()
            if hit.sample() is not None:
                entries = hit.tilemap()
                blends.add(emu.read(0x04000052, 2))  # BLDALPHA: evb << 8 | eva
                if shape(entries) in hit_maps:
                    matched += 1
                elif any(shape(entries)):
                    strangers.append(tick)
            if emu.read(mage + 0x0C, 4) & 2 and emu.read(MAP_SIZE, 2) == 15 and fire.seen:
                break
        emu.wait(600)
        fire.result()
        hit.result()
        check(8 << 8 | 16 in blends, f"the hit flash blend was not applied (BLDALPHA {sorted(blends)})")
        print(f"      BLDALPHA during the hit flash: {[hex(b) for b in sorted(blends)]}")
        # Tiles are uploaded a frame before the tilemap follows, so allow isolated mismatches.
        lingering = [t for t in strangers if t - 1 in strangers and t - 2 in strangers]
        print(f"      hit tilemap samples: {matched} hit frames, other content at ticks {strangers}")
        check(matched >= 10 and not lingering,
              f"the tilemap after the impact was overwritten ({matched} good, bad at {strangers})")
        passed("mGBA: the hit flash kept its tilemap; the cast background was gone before it")
        check(emu.read(mage + 0x0C, 4) & 2, "the Fire attack did not finish")
        screenshot(emu, "fire-after")
        after = emu.read(enemy + 0x13)
        passed(f"mGBA: the battle returned to the map (enemy HP {hp} -> {after})")
    finally:
        emu.close()


def main():
    base_rom = os.environ.get("FE8_US_ROM") or build_rom.DEFAULT_BASE_ROM
    shutil.rmtree(WORK, ignore_errors=True)
    WORK.mkdir(parents=True)
    try:
        project = make_project(base_rom)
        hooks, _ = build_rom.build(base_rom, project, WORK / "build")
        base = open(base_rom, "rb").read()
        rom = (WORK / "build" / "MyHack.gba").read_bytes()
        check(test_rom.apply_bps(base, (WORK / "build" / "MyHack.bps").read_bytes()) == rom,
              "BPS does not reproduce the ROM")
        passed(f"built {[e['id'] for e in hooks['custom_effects']]}; BPS round trip")
        play(WORK / "build" / "MyHack.gba", project)
    except (AssertionError, build_rom.BuildError, fe8_effects.EffectError, OSError) as error:
        print(f"FAIL  {error}", file=sys.stderr)
        return 1
    print("all effect tests passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
