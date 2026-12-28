#!/usr/bin/env python3
"""Live libmgba check of a customized battle animation: python tools/test_banim.py

Copies project/ to build/test/banim, gives Eirika's class a new battle animation,
builds it, triggers the Chapter 1 ambush and lets an enemy attack Eirika. The
custom sheets must reach OBJ VRAM, the counter-attack must land and the game must
return to turn 2. Two edits are played: "hand" changes pixels, durations and
frame count directly in the front modes of anim.json (as a creator would);
"short" cuts the attack to end before its old hit frame (as the Class Editor does).
Needs the same tools as tools/test_rom.py (FE8_US_ROM, MSYS2_BIN).
"""
import json
import os
import shutil
import struct
import sys
import time

import test_rom
from test_rom import A, B, BLUE, MAP_SIZE, PLAY_ST, RED, ROOT, START, TEST, UNIT_SIZE, UP, check, passed

sys.path.insert(0, str(ROOT / "server"))
import build_rom  # noqa: E402
import fe8_banim  # noqa: E402
import fe8_gfx  # noqa: E402

EIRIKA_CLASS, EIRIKA_SWORD_ANIM, NEW_ANIM = 2, 3, 202
SHEET_VRAM = (0x06014000, 0x06016000)  # left and right battle sprite
SIGNATURE = 64  # words of a sheet compared against VRAM


def make_project(base_rom, variant):
    project = TEST / f"banim-{variant}"
    shutil.rmtree(project, ignore_errors=True)
    shutil.copytree(ROOT / "project", project, ignore=shutil.ignore_patterns("build"))
    directory = project / "battle_anims" / str(NEW_ANIM)
    info = fe8_banim.export_anim(open(base_rom, "rb").read(), EIRIKA_SWORD_ANIM, directory, NEW_ANIM)

    # Paint a block above the fighter in every drawn frame of the attack and crit sheets.
    frame_w, frame_h = info["frameWidth"], info["frameHeight"]
    for name in ("melee_attack", "melee_crit"):
        sheet = directory / info["sheets"][name]
        width, height, pixels, colours = fe8_banim._indexed_pixels(sheet.read_bytes())
        columns = width // frame_w
        for number in range(columns * (height // frame_h)):
            left, top = number % columns * frame_w, number // columns * frame_h
            if not any(any(pixels[(top + y) * width + left:(top + y) * width + left + frame_w])
                       for y in range(frame_h)):
                continue
            for y in range(info["originY"] - 56, info["originY"] - 40):
                start = (top + y) * width + left + info["originX"] - 8
                pixels[start:start + 16] = bytes([15]) * 16
        sheet.write_bytes(fe8_banim.encode_indexed_png(width, height, pixels, colours))

    for mode in ("melee_attack", "melee_crit"):
        steps = info["modes"][mode]
        if variant == "hand":  # slower swing and four extra frames, front layer only
            for step in [s for s in steps if "frame" in s][:6]:
                step["duration"] += 10
            at = next(i for i, s in enumerate(steps) if "frame" in s)
            steps[at:at] = [{"frame": steps[at]["frame"], "duration": 4} for _ in range(4)]
        else:
            frames = [s for s in steps if "frame" in s][:fe8_banim.hit_frame(steps)]
            fe8_banim.set_frames(info, mode, frames)
    fe8_banim.save_info(directory, info)

    (project / "classes.json").write_text(json.dumps(
        {"format": 1, "classes": {str(EIRIKA_CLASS): {"battleAnims": {"0": NEW_ANIM}}}}), encoding="utf-8")
    return project


def screenshot(emu, name):
    emu.shot(name)
    with open(TEST / f"{name}.ppm", "rb") as file:
        _, size, _, body = file.read().split(b"\n", 3)
    width, height = map(int, size.split())
    rgba = b"".join(body[i:i + 3] + b"\xff" for i in range(0, width * height * 3, 3))
    (TEST / f"{name}.png").write_bytes(fe8_gfx.encode_png(width, height, rgba))


def play(base_rom, variant):
    project = make_project(base_rom, variant)
    hooks, _ = build_rom.build(base_rom, project, project / "build")
    built = next(a for a in hooks["custom_battle_anims"] if a["id"] == NEW_ANIM)
    rom = (project / "build" / "MyHack.gba").read_bytes()
    signatures = {fe8_banim.unlz77(rom, address - build_rom.GBA)[:SIGNATURE * 4]: index
                  for index, address in enumerate(built["sheets"])}
    passed(f"built animation {NEW_ANIM}: {built['frames']} frames in {len(built['sheets'])} sheets")

    emu = test_rom.Emulator(project / "build" / "MyHack.gba")
    emu.deadline = time.monotonic() + 420
    try:
        for i in range(300):
            if emu.read(MAP_SIZE, 2) == 15:
                break
            emu.tap(START if i < 6 else A, 60)
        check(emu.read(MAP_SIZE, 2) == 15, "custom map did not load")
        emu.advance_until(lambda: emu.cursor() == (2, 8), "the first player phase")
        emu.wait(150)
        emu.act((2, 8), (7, 8), UP)
        emu.advance_until(lambda: len(emu.enemies()) == 3, "the ambush")
        for _ in range(8):
            emu.tap(B, 40)
        emu.wait(120)

        def health():
            return ([emu.read(BLUE + i * UNIT_SIZE + 0x13) for i in range(2)],
                    [emu.read(RED + i * UNIT_SIZE + 0x13) for i in range(3)])

        before = health()
        emu.act((1, 8), (1, 9), UP)  # Seth waits: the enemy phase starts

        seen, shots = set(), 0
        for step in range(900):
            emu.wait(4)
            for address in SHEET_VRAM:
                head = emu.read(address, 4)
                if not any(s[:4] == head.to_bytes(4, "little") for s in signatures):
                    continue
                data = b"".join(emu.read(address + 4 * i, 4).to_bytes(4, "little") for i in range(SIGNATURE))
                if data in signatures:
                    if signatures[data] not in seen or (shots < 12 and step % 6 == 0):
                        screenshot(emu, f"banim-{variant}-{shots:02d}")
                        shots += 1
                    seen.add(signatures[data])
            if step % 25 == 24:
                if emu.read(PLAY_ST + 0x10, 2) == 2 and emu.read(PLAY_ST + 0x0F) == 0:
                    break
                emu.tap(A, 2)
        check(len(seen) >= 2, f"custom sheets did not reach VRAM (saw {sorted(seen)})")
        passed(f"mGBA: custom sheets {sorted(seen)} were displayed in battle (build/test/banim-{variant}-*.png)")
        check(emu.read(PLAY_ST + 0x10, 2) == 2 and emu.read(PLAY_ST + 0x0F) == 0,
              "the battle did not finish and return to player phase")
        after = health()
        check(sum(after[1]) < sum(before[1]), f"Eirika's strike did no damage: {before} -> {after}")
        check(emu.read(MAP_SIZE, 2) == 15, "left the map")
        passed(f"mGBA: attack, hit and finish completed; HP {before} -> {after}, turn 2 reached")
    finally:
        emu.close()


def main():
    base_rom = os.environ.get("FE8_US_ROM") or build_rom.DEFAULT_BASE_ROM
    TEST.mkdir(parents=True, exist_ok=True)
    for variant in ("hand", "short"):
        play(base_rom, variant)


if __name__ == "__main__":
    try:
        main()
    except (AssertionError, OSError) as error:
        print(f"FAIL  {error}", file=sys.stderr)
        sys.exit(1)
