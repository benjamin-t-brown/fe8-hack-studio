#!/usr/bin/env python3
"""Self-test for the Chapter 1 vertical slice.

1. Builds the ROM, checks the build is deterministic, the BPS round trip and the header.
2. Plays it in libmgba: enemy-less start, AREA ambush, LOCA switch ambush, victory.
3. Runs it in super-sacred-stones' headless engine with its scenario harness.

Environment: FE8_US_ROM, SSS_DIR (super-sacred-stones checkout),
FE8_HEADLESS_EXE (prebuilt US fe8_headless), MSYS2_BIN (gcc, cmake, libmgba).
"""
import json
import os
import shutil
import struct
import subprocess
import sys
import time
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "build"
TEST = BUILD / "test"
sys.path.insert(0, str(ROOT / "tools"))
sys.dont_write_bytecode = True
import build_rom  # noqa: E402

MSYS2_BIN = os.environ.get("MSYS2_BIN", "C:/msys64/ucrt64/bin")
SSS_DIR = Path(os.environ.get("SSS_DIR", "C:/progs/super-sacred-stones"))
os.environ["PATH"] = MSYS2_BIN + os.pathsep + os.environ["PATH"]

# FE8 US RAM.
PLAY_ST, BM_ST, MAP_SIZE, MSG_BUFFER = 0x0202BCF0, 0x0202BCB0, 0x0202E4D4, 0x0202A6AC
BLUE, RED, UNIT_SIZE = 0x0202BE4C, 0x0202CFBC, 0x48
A, B, START, RIGHT, LEFT, UP, DOWN = 1, 2, 8, 16, 32, 64, 128


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def passed(message):
    print(f"PASS  {message}")


def run(args, timeout, **kwargs):
    result = subprocess.run(args, capture_output=True, text=True, timeout=timeout, **kwargs)
    check(result.returncode == 0,
          f"{' '.join(map(str, args))} exited {result.returncode}:\n{result.stdout[-4000:]}{result.stderr[-4000:]}")
    return result


# ---- build, patch and header --------------------------------------------------

def apply_bps(source, patch):
    check(patch[:4] == b"BPS1", "bad BPS magic")
    check(zlib.crc32(patch[:-4]) == struct.unpack("<I", patch[-4:])[0], "BPS patch CRC mismatch")
    position = 4

    def number():
        nonlocal position
        value, shift = 0, 1
        while True:
            byte = patch[position]
            position += 1
            value += (byte & 0x7F) * shift
            if byte & 0x80:
                return value
            shift <<= 7
            value += shift

    source_size, target_size, metadata = number(), number(), number()
    check(source_size == len(source), "BPS source size mismatch")
    position += metadata
    target = bytearray()
    source_offset = target_offset = 0
    while position < len(patch) - 12:
        action = number()
        command, length = action & 3, (action >> 2) + 1
        if command == 0:
            target += source[len(target):len(target) + length]
        elif command == 1:
            target += patch[position:position + length]
            position += length
        else:
            data = number()
            delta = (data >> 1) * (-1 if data & 1 else 1)
            if command == 2:
                source_offset += delta
                target += source[source_offset:source_offset + length]
                source_offset += length
            else:
                target_offset += delta
                for _ in range(length):
                    target.append(target[target_offset])
                    target_offset += 1
    source_crc, target_crc = struct.unpack("<II", patch[-12:-4])
    check(zlib.crc32(source) == source_crc, "BPS source CRC mismatch")
    check(len(target) == target_size and zlib.crc32(target) == target_crc, "BPS target CRC mismatch")
    return bytes(target)


def test_build(base_rom):
    started = time.monotonic()
    run([sys.executable, ROOT / "tools/build_rom.py", "--base-rom", base_rom], 60)
    elapsed = time.monotonic() - started
    check(elapsed < 5, f"build took {elapsed:.1f}s")
    passed(f"build_rom.py finished in {elapsed:.2f}s")

    base = Path(base_rom).read_bytes()
    rom = (BUILD / "MyHack.gba").read_bytes()
    patch = (BUILD / "MyHack.bps").read_bytes()
    run([sys.executable, ROOT / "tools/build_rom.py", "--base-rom", base_rom, "--out", TEST / "again"], 60)
    for name in ("MyHack.gba", "MyHack.bps", "hooks.json"):
        check((BUILD / name).read_bytes() == (TEST / "again" / name).read_bytes(), f"{name} is not deterministic")
    passed("two builds are byte-identical")

    check(apply_bps(base, patch) == rom, "BPS does not reproduce MyHack.gba")
    passed("BPS applied to the clean ROM reproduces MyHack.gba byte for byte")

    check(rom[0x04:0xA0] == base[0x04:0xA0], "header logo changed")
    check(rom[0xA0:0xB0] == base[0xA0:0xB0] and rom[0xB2] == 0x96, "header title/code changed")
    check(rom[0xBD] == (-sum(rom[0xA0:0xBD]) - 0x19) & 0xFF, "header checksum is wrong")
    passed("GBA header and checksum are valid")


# ---- mGBA ---------------------------------------------------------------------

class Emulator:
    def __init__(self, rom):
        probe = BUILD / "mgba_probe.exe"
        run([Path(MSYS2_BIN) / "gcc.exe", "-O2", "-Wall", "-Werror", "-o", probe,
             ROOT / "tools/mgba_probe.c", "-lmgba"], 120)
        self.process = subprocess.Popen([str(probe), str(rom)], stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, text=True)
        self.deadline = time.monotonic() + 120
        check(self.process.stdout.readline().strip() == "ready", "mGBA could not load the ROM")

    def close(self):
        self.process.kill()
        self.process.wait()

    def command(self, line):
        check(time.monotonic() < self.deadline, "mGBA playthrough timed out")
        self.process.stdin.write(line + "\n")
        self.process.stdin.flush()
        reply = self.process.stdout.readline().strip()
        check(reply not in ("", "fail", "unknown"), f"mGBA probe failed on {line!r}")
        return reply

    def wait(self, frames):
        self.command(f"run 0 {frames}")

    def tap(self, key, after=10):
        self.command(f"run {key} 4")
        self.wait(after)

    def read(self, address, width=1):
        return int(self.command(f"read {width} {address}"))

    def shot(self, name):
        self.command(f"shot {TEST / (name + '.ppm')}")

    def message(self):
        raw = b"".join(self.read(MSG_BUFFER + i, 4).to_bytes(4, "little") for i in range(0, 96, 4))
        return raw.split(b"\0")[0]

    def cursor(self):
        return self.read(BM_ST + 0x14, 2), self.read(BM_ST + 0x16, 2)

    def units(self, array, count):
        found = []
        for i in range(count):
            unit = array + i * UNIT_SIZE
            if self.read(unit, 4):
                character = self.read(self.read(unit, 4) + 4)
                found.append((character, self.read(unit + 0x10), self.read(unit + 0x11)))
        return found

    def enemies(self):
        return self.units(RED, 8)

    def move_cursor(self, x, y):
        for _ in range(64):
            cx, cy = self.cursor()
            if (cx, cy) == (x, y):
                return
            self.tap(RIGHT if cx < x else LEFT if cx > x else DOWN if cy < y else UP, 12)
        raise AssertionError(f"cursor did not reach ({x},{y}); it is at {self.cursor()}")

    def act(self, start, end, menu_key=None):
        """Select the unit at start, move it to end, pick a menu entry (UP: Wait, the last one)."""
        self.move_cursor(*start)
        self.tap(A, 40)
        self.move_cursor(*end)
        self.tap(A, 90)
        if menu_key:
            self.tap(menu_key, 20)
        self.tap(A, 30)

    def advance_until(self, condition, what):
        """Press A through dialogue until condition() holds."""
        for _ in range(40):
            if condition():
                return
            self.tap(A, 40)
        self.shot("failure")
        raise AssertionError(f"timed out waiting for {what} (see build/test/failure.ppm)")


def test_mgba():
    emu = Emulator(BUILD / "MyHack.gba")
    try:
        # Title screen, New Game, Easy mode and the intro (START skips) until Turn 1.
        for i in range(300):
            if emu.read(MAP_SIZE, 2) == 15:
                break
            emu.tap(START if i < 6 else A, 60)
        check(emu.read(MAP_SIZE, 2) == 15 and emu.read(MAP_SIZE + 2, 2) == 12, "custom 15x12 map did not load")
        seen = set()

        def idle():
            seen.add(emu.message())
            return emu.cursor() == (2, 8)

        emu.advance_until(idle, "the first player phase")
        emu.wait(150)
        check(any(b"far too quiet" in m for m in seen), "opening dialogue was not shown")
        check(emu.read(PLAY_ST + 0x0E) == 0 and emu.read(PLAY_ST + 0x10, 2) == 1, "not at Chapter 1, turn 1")
        check(emu.units(BLUE, 4) == [(1, 2, 8), (2, 1, 8)], f"player units: {emu.units(BLUE, 4)}")
        check(emu.enemies() == [], "map must start without enemies")
        emu.shot("mgba-start")
        passed("mGBA: boots New Game into custom Chapter 1 (15x12), two units, no enemies")
        emu.command("save")

        def check_no_victory():
            for _ in range(12):  # B dismisses dialogue and menus but never opens one
                emu.tap(B, 40)
                check(b"road is clear" not in emu.message(), "victory fired while the ambush wave is alive")
                check(emu.read(MAP_SIZE, 2) == 15, "the chapter ended while the ambush wave is alive")

        ambush = [(0x80, 11, 8), (0x83, 11, 5), (0x80, 9, 2)]
        spawned = lambda: len(emu.enemies()) == 3

        # AREA path, after a harmless action that must not count as "all enemies defeated".
        emu.act((1, 8), (1, 9), UP)
        emu.wait(240)
        check(emu.enemies() == [] and emu.read(MAP_SIZE, 2) == 15, "ambush or victory fired too early")
        check(b"road is clear" not in emu.message(), "victory fired on the enemy-less map")
        passed("mGBA: waiting on the enemy-less map triggers neither ambush nor victory")
        emu.act((2, 8), (7, 8), UP)
        emu.advance_until(spawned, "the AREA ambush")
        check(sorted(emu.enemies()) == sorted(ambush), f"ambush units: {emu.enemies()}")
        emu.advance_until(lambda: b"ambush" in emu.message(), "the ambush dialogue")
        emu.wait(30)
        emu.shot("mgba-area-ambush")
        check_no_victory()
        passed("mGBA: stepping into the AREA trigger spawns the 3-enemy wave")

        # LOCA path: the switch, then the area tile (same flag, so no second wave), then victory.
        emu.command("load")
        emu.act((1, 8), (3, 5))  # "Visit" is the first menu entry
        emu.advance_until(spawned, "the switch ambush")
        check(sorted(emu.enemies()) == sorted(ambush), f"ambush units: {emu.enemies()}")
        check_no_victory()
        emu.move_cursor(3, 5)  # Seth is mounted: end his Canto move where he stands
        emu.tap(A, 60)
        emu.tap(A, 60)  # "Wait" in the menu that follows
        check_no_victory()
        emu.shot("mgba-switch-ambush")
        passed("mGBA: visiting the LOCA switch spawns the same wave")
        check(len(emu.enemies()) == 3, "wave changed unexpectedly")
        for i in range(8):  # remove the enemies, as if all were defeated
            for byte in range(4):
                emu.command(f"write {RED + i * UNIT_SIZE + byte} 0")
        emu.act((2, 8), (7, 8), UP)
        emu.advance_until(lambda: b"road is clear" in emu.message(), "victory")
        check(emu.enemies() == [], "the area trigger spawned a second wave")
        emu.wait(60)
        emu.shot("mgba-victory")
        passed("mGBA: one wave only, and defeating it runs the victory scene")
    finally:
        emu.close()


# ---- super-sacred-stones ------------------------------------------------------

def headless_exe():
    if os.environ.get("FE8_HEADLESS_EXE"):
        return Path(os.environ["FE8_HEADLESS_EXE"])
    check((SSS_DIR / "CMakeLists.txt").is_file(), f"super-sacred-stones not found at {SSS_DIR} (set SSS_DIR)")
    out = BUILD / "sss-headless-us"
    if not (out / "build.ninja").is_file():
        run(["cmake", "-S", SSS_DIR, "-B", out, "-G", "Ninja", "-DFE8_HOST=headless", "-DFE8_REGION=us",
             "-DCMAKE_BUILD_TYPE=Release", "-DCMAKE_C_COMPILER=clang", "-DCMAKE_CXX_COMPILER=clang++",
             "-DCMAKE_ASM_COMPILER=clang"], 300)
    run(["cmake", "--build", out, "--target", "fe8_headless"], 1200)
    return out / "fe8_headless.exe"


def test_native(exe):
    ready = {"chapter_id": 0, "milestone": "map_ready"}
    eirika = {"charId": 1, "faction": "blue"}  # on foot: no Canto move left pending
    lancer = {"charId": 0x83, "faction": "red"}
    later = {"frame": 900}  # after the map_ready observation of the enemy-less start

    def scenario(name, steps):
        data = {
            "version": 1, "mode": "scenario", "save": {"source": "new", "slot": 0},
            "start": {"chapter_id": 0, "animations": False},
            "limits": {"frames": 4000, "step_frames": 3000, "wall_seconds": 90},
            "steps": [{"id": "start", "at": ready, "op": "dump_ppm", "name": f"{name}-start"}, *steps],
            "assertions": [
                {"id": "booted", "kind": "reach_chapter", "chapter_id": 0, "by_frame": 3000},
                {"id": "no-enemies", "kind": "unit", "at": ready, "select": lancer, "exists": False},
                {"id": "spawned", "kind": "unit", "at": {"frame": 3900}, "select": lancer,
                 "equals": {"classId": 78, "faction": "red"}},
            ],
        }
        path = TEST / f"{name}.json"
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        return path

    scenarios = {
        "native-area": [{"id": "step-on-area", "at": later, "op": "map_event",
                         "trigger": {"kind": "area", "actor": eirika, "x": 7, "y": 8, "ordinal": 0}}],
        "native-switch": [
            {"id": "to-switch", "at": ready, "op": "edit_units",
             "units": [{"op": "edit", "select": eirika, "x": 3, "y": 5}]},
            {"id": "visit", "at": later, "op": "map_event",
             "trigger": {"kind": "visit", "actor": eirika, "x": 3, "y": 5}}],
    }
    # The patched ROM intentionally fails the port's clean-ROM SHA-1 check.
    env = dict(os.environ, FE8_DEV_SKIP_ROM_CHECK="1", PYTHONDONTWRITEBYTECODE="1")
    for name, steps in scenarios.items():
        out = TEST / name
        shutil.rmtree(out, ignore_errors=True)
        chapter = json.loads((BUILD / "hooks.json").read_text())["chapters"]["ch01"]
        run([sys.executable, SSS_DIR / "tools/port/test_harness.py", "--target", "headless", "--exe", exe,
             "--rom", BUILD / "MyHack.gba", "--scenario", scenario(name, steps), "--out", out], 180, env=env)
        traces = list(out.glob("*/trace.jsonl"))
        check(len(traces) == 1, f"{name}: expected one trace")
        records = [json.loads(line) for line in traces[0].read_text(encoding="utf-8").splitlines()]
        started = [r["event"] for r in records if r["type"] == "event_start"]
        check(started.count(chapter["scripts"]["ambush"]) == 1, f"{name}: the ambush did not run exactly once")
        check(all(r["chapter_id"] in (0, None) for r in records), f"{name}: left Chapter 1")
        passed(f"super-sacred-stones: {name} (boots Chapter 1 enemy-less, trigger spawns the ambush)")


def main():
    base_rom = os.environ.get("FE8_US_ROM") or build_rom.DEFAULT_BASE_ROM
    TEST.mkdir(parents=True, exist_ok=True)
    try:
        test_build(base_rom)
        test_mgba()
        test_native(headless_exe())
    except (AssertionError, OSError, subprocess.TimeoutExpired) as error:
        print(f"FAIL  {error}", file=sys.stderr)
        return 1
    print("all tests passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
