#!/usr/bin/env python3
"""Compile project/ into build/MyHack.gba, build/MyHack.bps and build/hooks.json.

New data is written into unused (0xFF) space of the clean FE8 US ROM and reached
by repointing tables the game (and super-sacred-stones) reads from ROM. Vanilla
terrain stat overrides are edited in place. Game code is patched by the custom
mechanics (mechanics/*.c, compiled to Thumb and hooked in on every build), for
net-new terrain ids (the bound of the four move-cost copy loops) and by opt-in
campaign.json features.
The output depends only on the base ROM, the project and the ARM compiler
(arm-vita-eabi or arm-none-eabi GCC; set ARM_PREFIX to choose).
"""
import argparse
import base64
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fe8_banim  # noqa: E402
import fe8_effects  # noqa: E402
import fe8_features  # noqa: E402
import fe8_gfx  # noqa: E402
import fe8_tileanim  # noqa: E402
import fe8_tileset  # noqa: E402
import rpgscript_fe8  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_BASE_ROM = ("C:/progs/msys2/tmp/opencode/rom/"
                    "Fire Emblem - The Sacred Stones (USA, Australia).gba")
BASE_SHA1 = "c25b145e37456171ada4b0d440bf88a19f4d509f"
GBA = 0x08000000

# FE8 US addresses (file offsets).
FREE_START, FREE_END = 0xB2A610, 0xC00000
CHAPTER_TABLE, CHAPTER_SIZE, CHAPTER_COUNT = 0x8B0890, 0x94, 79
CHAP_TITLE_TABLE = 0xA01208
ASSET_TABLE = 0x8B363C
MSG_TABLE = 0x15D48C
HUFFMAN_NODES, HUFFMAN_ROOT_PTR = 0x15A72C, 0x15D488
EVENT_SCRIPT_GAME_OVER = 0x08592104
EVENT_SCRIPT_PREP_SCREEN = 0x08591FD8
PORTRAIT_TABLE_BASE, PORTRAIT_TABLE, PORTRAIT_SIZE, VANILLA_PORTRAITS = 0x8ACBC4, 0x8ACBE0, 0x1C, 172
CHARACTER_TABLE, CHARACTER_SIZE, CHARACTER_COUNT = 0x803D64, 0x34, 255
CLASS_TABLE, CLASS_SIZE, CLASS_COUNT = 0x807164, 0x54, 127
MAP_SPRITE_TABLE, VANILLA_SPRITES = 0x8AF880, 107
MOVING_MAP_SPRITE_TABLE = 0x9A2E00
MAP_SPRITE_PALETTE_PLAYER = 0x59EE20
CODE_SCAN_END = 0x0C0000
# src/icon.c keeps a {refCount, slot} pair per icon id in sIconTable[224], 4 bytes apart,
# and only reads bytes 0 and 1. These index shifts are its only two users, so a 2-byte
# stride fits every usable icon id (and all 256 entries) in the same RAM: (offset, `lsls #2`, `lsls #1`).
ICON_TABLE_STRIDE = ((0x3656, 0x00A1, 0x0061), (0x3710, 0x0080, 0x0040))

# Event opcodes (include/eventscript.h).
EV_END, EV_EVSET, EV_EVCHECK, EV_LABEL, EV_BRANCH, EV_ASMC, EV_STALL = 0x01, 0x02, 0x03, 0x08, 0x0C, 0x0D, 0x0E
EV_CHECKVARIOUS, EV_SETTEXTTYPE, EV_DISPLAYTEXT, EV_ENDTEXT = 0x19, 0x1A, 0x1B, 0x1D
EV_CAMERA, EV_CHANGECHAPTER, EV_LOADUNIT, EV_ENUN = 0x26, 0x2A, 0x2C, 0x30
EV_CALL, EV_FADE = 0x0A, 0x17
# Event list entry kinds.
LIST_END, LIST_FLAG, LIST_TURN, LIST_LOCA, LIST_AREA = 0, 1, 2, 5, 11
TILE_COMMAND_VISIT = 0x10
VISITABLE_TERRAIN = (0x03, 0x05)  # village, house
EVFLAG_DEFEAT_ALL, EVFLAG_GAMEOVER = 6, 101


# Terrains. Every table indexed by terrain id is TERRAIN_COUNT bytes, and they are
# contiguous: move costs (normal, rain, snow), Avo/Def/Res, healing, battle ground
# and battle background tables (src/data_terrains.c).
TERRAIN_COUNT = 0x41  # vanilla ids 0x00..0x40
TERRAIN_MAX_ID = 0x7F  # gWorkingTerrainMoveCosts has room for 0xA0 entries
TERRAIN_TABLES, TERRAIN_TABLES_END = 0x80B808, 0x80D270
TERRAIN_NAME_TABLE = 0x80D374  # u16 message id per terrain
# `cmp rN, #0x40` in SetWorkingMoveCosts and the three AI variants of it.
MOVE_LOOP_BOUNDS = ((0x1A4DE, 2), (0x40DFA, 2), (0x40E1E, 2), (0x40E50, 3))
# Empty vanilla messages, used for new terrain names.
SPARE_MESSAGES = (*range(0x404, 0x40B), *range(0x419, 0x41D), *range(0x42A, 0x42D),
                  *range(0x43B, 0x43E), *range(0x458, 0x45C), 0x45D, *range(0x45F, 0x462),
                  0x463, 0x465, 0x469, 0x46B, *range(0x46D, 0x470), 0x4DA, 0x52B, 0x52C,
                  *range(0x534, 0x539), 0x584, 0x66D)


def _table(number):
    return TERRAIN_TABLES + TERRAIN_COUNT * number


def _weathers(*numbers):
    """Normal, rain and snow table offsets of movement classes."""
    return tuple(_table(n + weather) for n in numbers for weather in (0, 17, 33))


# Studio movement groups. The first table of each group supplies the vanilla value.
MOVE_GROUPS = (
    ("foot", "Foot", _weathers(1, 0, 3, 5, 7, 9)),   # recruit, lord, fighter, brigand, thief, civilian
    ("knight", "Knight", _weathers(2)),
    ("cavalry", "Cavalry", _weathers(10, 11, 12, 13)),  # horses and beasts
    ("flier", "Flier", _weathers(14)),
    ("water", "Pirate/Water", _weathers(6, 4)),      # pirate, berserker
    ("mage", "Mage", _weathers(8)),
)
# Class terrain bonuses: (ground units, fliers).
BONUS_TABLES = {"avo": (0x80C479, 0x80C53C), "def": (0x80C4BA, 0x80C57D), "res": (0x80C4FB, 0x80C5BE)}
HEAL_TABLES = (0x80C744, 0x80C785)


class BuildError(Exception):
    pass


def require(condition, message):
    if not condition:
        raise BuildError(message)


def read_json(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise BuildError(f"{path}: {error}")
    require(data.get("format") == 1, f"{path}: unsupported or missing \"format\"")
    return data


class Rom:
    def __init__(self, base):
        self.base = base
        self.data = bytearray(base)
        self.cursor = FREE_START
        self.repointed = []
        self.asset_table = ASSET_TABLE  # moves when the table is relocated

    def u32(self, offset):
        return struct.unpack_from("<I", self.data, offset)[0]

    def u16(self, offset):
        return struct.unpack_from("<H", self.data, offset)[0]

    def alloc(self, blob):
        """Place blob in free space, 4-byte aligned, and return its GBA address."""
        start = (self.cursor + 3) & ~3
        end = start + len(blob)
        require(end <= FREE_END, "out of ROM free space")
        require(self.base[start:end] == b"\xff" * len(blob), f"free space at {start:#x} is in use")
        self.data[start:end] = blob
        self.cursor = end
        return GBA + start

    def words(self, values):
        return self.alloc(struct.pack(f"<{len(values)}I", *values))

    def repoint(self, table, table_offset, index, address):
        entry = table_offset + 4 * index
        self.repointed.append({"table": table, "index": index, "entry": GBA + entry,
                               "old": self.u32(entry), "new": address})
        struct.pack_into("<I", self.data, entry, address)


def lz77(data):
    """GBA BIOS LZ77 (type 0x10). Displacement is >= 2 so it is VRAM-safe."""
    out = bytearray(struct.pack("<I", 0x10 | len(data) << 8))
    pos = 0
    while pos < len(data):
        flag_at = len(out)
        out.append(0)
        for bit in range(8):
            if pos >= len(data):
                break
            best, distance = 0, 0
            for back in range(2, min(pos, 0x1000) + 1):
                length = 0
                while (length < 18 and pos + length < len(data)
                       and data[pos - back + length] == data[pos + length]):
                    length += 1
                if length > best:
                    best, distance = length, back
                    if length == 18:
                        break
            if best >= 3:
                out[flag_at] |= 0x80 >> bit
                out += struct.pack(">H", (best - 3) << 12 | (distance - 1))
                pos += best
            else:
                out.append(data[pos])
                pos += 1
    out += bytes(-len(out) % 4)
    return bytes(out)


def lz77_decompress(data, offset):
    size = struct.unpack_from("<I", data, offset)[0] >> 8
    offset += 4
    out = bytearray()
    while len(out) < size:
        flags = data[offset]
        offset += 1
        for bit in range(8):
            if len(out) >= size:
                break
            if flags & 0x80 >> bit:
                token = data[offset] << 8 | data[offset + 1]
                offset += 2
                for _ in range((token >> 12) + 3):
                    out.append(out[-(token & 0xFFF) - 1])
            else:
                out.append(data[offset])
                offset += 1
    return bytes(out)


_HUFFMAN_CACHE = {}


def huffman_codes(rom):
    """Map each symbol of the game's text tree to its bit string."""
    key = (rom.u32(HUFFMAN_ROOT_PTR), hashlib.sha1(rom.data[HUFFMAN_NODES:HUFFMAN_NODES + 256]).digest())
    cached = _HUFFMAN_CACHE.get(key)
    if cached is not None:
        return cached
    codes = {}
    stack = [(rom.u32(HUFFMAN_ROOT_PTR) - GBA, [])]
    while stack:
        node, bits = stack.pop()
        value = rom.u32(node)
        if value & 0x80000000:
            codes.setdefault(value & 0xFFFF, bits)
        else:
            stack.append((HUFFMAN_NODES + 4 * (value & 0xFFFF), bits + [0]))
            stack.append((HUFFMAN_NODES + 4 * (value >> 16), bits + [1]))
    _HUFFMAN_CACHE[key] = codes
    return codes


def huffman_encode(codes, raw):
    """Encode a NUL-terminated message in the fewest bits.

    Symbols are one byte or a byte pair. Most letters only exist in pairs, so a
    printable character may also pair with 0x1F, the text engine's no-op.
    """
    best = [None] * (len(raw) + 1)  # best[i]: (bit count, symbol, next i) for raw[i:]
    best[len(raw)] = (0, None, None)
    for pos in range(len(raw) - 1, -1, -1):
        options = [(raw[pos], 1)]
        if pos + 1 < len(raw) and raw[pos + 1]:
            options.append((raw[pos] | raw[pos + 1] << 8, 2))
        if 0x20 <= raw[pos] <= 0x7E:
            options.append((raw[pos] | 0x1F << 8, 1))
        for symbol, size in options:
            if symbol in codes and best[pos + size] is not None:
                cost = len(codes[symbol]) + best[pos + size][0]
                if best[pos] is None or cost < best[pos][0]:
                    best[pos] = (cost, symbol, pos + size)
    require(best[0] is not None, f"message cannot be encoded with the game's text tree: {raw!r}")
    bits = []
    pos = 0
    while pos < len(raw):
        _, symbol, pos = best[pos]
        bits += codes[symbol]
    out = bytearray((len(bits) + 7) // 8)
    for i, bit in enumerate(bits):
        out[i // 8] |= bit << (i % 8)
    return bytes(out)


def find_unencodable(codes, raw):
    """Return a short human-readable snippet of the first unencodable sequence in `raw`, or None."""
    n = len(raw)
    ok = [False] * (n + 1)
    ok[n] = True
    for pos in range(n - 1, -1, -1):
        options = [(raw[pos], 1)]
        if pos + 1 < n and raw[pos + 1]:
            options.append((raw[pos] | raw[pos + 1] << 8, 2))
        if 0x20 <= raw[pos] <= 0x7E:
            options.append((raw[pos] | 0x1F << 8, 1))
        if any(sym in codes and ok[pos + size] for sym, size in options):
            ok[pos] = True
    if ok[0]:
        return None
    # Walk forward from pos 0 to the furthest reachable index, then report the stuck byte/pair.
    reach = [False] * (n + 1)
    reach[0] = True
    furthest = 0
    for pos in range(n):
        if not reach[pos]:
            continue
        furthest = pos
        if raw[pos] in codes or (0x20 <= raw[pos] <= 0x7E and (raw[pos] | 0x1F << 8) in codes):
            reach[pos + 1] = True
        if pos + 1 < n and raw[pos + 1] and (raw[pos] | raw[pos + 1] << 8) in codes:
            reach[pos + 2] = True
    chunk = raw[furthest:min(n, furthest + 2)]
    printable = "".join(chr(b) if 0x20 <= b <= 0x7E else ("\\n" if b == 0x01 else f"\\x{b:02x}") for b in chunk if b)
    return printable or f"\\x{raw[furthest]:02x}"


def text_bytes(text):
    require(all(c == "\n" or " " <= c <= "~" for c in text), f"text is not printable ASCII: {text!r}")
    return text.replace("\n", "\x01").encode("ascii")


def command(cmd, sub=0, arg=0, words=()):
    """One event instruction: header word plus extra words."""
    length = 2 + 2 * len(words)
    return [(cmd << 8 | length << 4 | sub) | (arg & 0xFFFF) << 16, *words]


# ---- custom mechanics (mechanics/*.c) -----------------------------------------

MECH_DIR = ROOT / "mechanics"
MECH_SOURCES = ("counter_rule.c", "rankless_weapon.c", "teleporter.c", "push_blocks.c",
                "intercept_trigger.c", "multi_tile.c", "giant_sprite.c")
MECH_CFLAGS = ("-std=gnu99", "-mcpu=arm7tdmi", "-mthumb", "-mthumb-interwork", "-mfloat-abi=soft",
               "-Os", "-ffreestanding", "-fno-builtin", "-fno-jump-tables", "-fno-common",
               "-fno-tree-loop-distribute-patterns", "-fomit-frame-pointer", "-Wall", "-Wextra", "-Werror")
MECH_MAX_TELEPORTERS = MECH_MAX_BLOCKS = MECH_MAX_PLATES = 32
MECH_MAX_INTERCEPTS = 32
MECH_MAX_FOOTPRINTS = 32
MECH_MAX_FOOTPRINT_SIZE = 3
MECH_MAX_GIANTS = 8
MECH_NO_CHAPTER = 0xFF
MECH_COUNTER_ANY = 0xFFFFFFFF
RANKLESS_TYPE = 0x0D  # no vanilla item has it
RANKLESS_ICON = 0xDF  # an icon no vanilla item uses
ITEM_TABLE, ITEM_SIZE = 0x809B10, 0x24
ITEM_ICONS = 0x5926F4
IA_WEAPON = 0x1
IA_LOCK_ANY = 0x3D3C00  # IA_LOCK_0..7 and IA_UNUSABLE
WEAPON_TYPES = {"sword": 0, "lance": 1, "axe": 2, "bow": 3, "anima": 5, "light": 6, "dark": 7,
                "monster": 0x0B, "rankless": RANKLESS_TYPE}
# (hook function, vanilla function it replaces, vanilla bytes it overwrites)
MECH_HOOKS = (
    ("Hook_BattleInitTargetCanCounter", 0x2C844, "10b51d4948680079"),
    ("Hook_CanUnitUseWeapon", 0x16574, "30b5041c0d1c002d"),
    ("Hook_GetBattleUnitUpdatedWeaponExp", 0x2C0B4, "f0b5071c0b203856"),
    ("Hook_GetWeaponTypeDisplayString", 0x16E20, "30b58bb06a460949"),
    ("Hook_GetBattleAnimationId", 0x58848, "f0b557464e464546e0b483b00c1c9946"),
    ("Hook_RefreshTerrainBmMap", 0x19A64, "f0b557464e464546"),
)
# stopOnEntry triggers: (hook, pointer slot in gProcScr_PlayerPhase, vanilla function it replaces).
# Installed only when a chapter has one.
INTERCEPT_HOOKS = (
    ("Hook_PlayerPhaseDisplayUnitMovement", 0x59ABA4, 0x1D624),
    ("Hook_PlayerPhaseApplyUnitMovement", 0x59ABBC, 0x1D470),
)
# Multi-tile units: (hook, vanilla function it replaces, vanilla bytes). Installed only when
# a class or unit has a footprint larger than 1x1.
FOOTPRINT_HOOKS = (
    ("Hook_RefreshEntityBmMaps", 0x1A1F4, "00b50e4800680021"),
    ("Hook_GenerateMovementMap", 0x1A4EC, "f0b5474680b4051c0f1c054905484860"),
    ("Hook_AddTarget", 0x4F8BC, "70b5464640b4114ca046114e35686c00"),
    ("Hook_MakeTargetListForWeapon", 0x251B4, "70b5464640b48846"),
)
# The inline anchor distance of BattleGenerateSimulationInternal and BattleGenerateRealInternal:
# (offset, bytes replaced, offset execution resumes at). Each ends before its literal pool.
FOOTPRINT_RANGE_SITES = (
    (0x2A164, "0a4c1022b25610203856111a002900da", 0x2A19A),
    (0x2A228, "84461022aa5610202056111a002900da", 0x2A260),
)
# Giant map sprites: (hook, vanilla function it replaces, vanilla bytes). Installed only
# when sprites.json has a 48x48 or 64x64 sprite.
GIANT_HOOK = ("Hook_PutUnitSpritesOam", 0x273A4, "70b51d48066800f0")
UNIT_MENU_ITEMS, UNIT_MENU_DEF, MENU_ITEM_SIZE = 0x59CA34, 0x59D1F0, 0x24
MENU_COMMANDS = (("Portal", "Mech_Warp"), ("Push N", "Mech_PushNorth"), ("Push E", "Mech_PushEast"),
                 ("Push S", "Mech_PushSouth"), ("Push W", "Mech_PushWest"))
TERRAIN_WALL_DAMAGED, TERRAIN_PILLAR, TERRAIN_SNAG = 0x1B, 0x1D, 0x33
TERRAIN_WALL, TERRAIN_PEAK = 0x1A, 0x12
TERRAIN_RUBBLE, TERRAIN_PLAINS = 0x1C, 0x01
# Built-in icon of the rankless type (colors of item icon palette 0; "0" is transparent).
RANKLESS_ICON_ART = (
    "0000000000000000",
    "0000000440000000",
    "0000004114000000",
    "0000004174000000",
    "0000041777400000",
    "0044417777444000",
    "0411777777777400",
    "0041777777774000",
    "0004177777740000",
    "0000477777400000",
    "0004777447774000",
    "0004774004774000",
    "0047740000477400",
    "0044000000004400",
    "0000000000000000",
    "0000000000000000",
)


def arm_toolchain():
    """The GCC prefix: ARM_PREFIX, vitasdk's, or arm-none-eabi on PATH."""
    candidates = [os.environ.get("ARM_PREFIX"), "C:/progs/vitasdk/bin/arm-vita-eabi-",
                  os.environ.get("VITASDK") and os.environ["VITASDK"] + "/bin/arm-vita-eabi-",
                  "arm-none-eabi-"]
    for prefix in candidates:
        if prefix and shutil.which(prefix + "gcc"):
            return prefix
    raise BuildError("no ARM compiler for mechanics/*.c (install devkitARM or vitasdk, or set ARM_PREFIX)")


_MECH_CACHE = {}
_PORTRAIT_CACHE = {}


def _build_cache_dir():
    d = Path(tempfile.gettempdir()) / "fe_hack_studio_cache"
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError:
        return None
    return d


def compile_mechanics(address):
    """Compile and link mechanics/*.c at `address`. Returns (Thumb blob, {symbol: address})."""
    prefix = arm_toolchain()

    h = hashlib.sha256()
    h.update(f"{address:#x}|{prefix}|{' '.join(MECH_CFLAGS)}".encode("utf-8"))
    for name in ("mechanics.h", *MECH_SOURCES):
        p = MECH_DIR / name
        if p.is_file():
            h.update(name.encode("utf-8") + b"\0" + p.read_bytes() + b"\0")
    key = h.hexdigest()[:24]
    if key in _MECH_CACHE:
        return _MECH_CACHE[key]
    cache_dir = _build_cache_dir()
    cache_file = (cache_dir / f"mech_{key}.json") if cache_dir else None
    if cache_file and cache_file.is_file():
        try:
            doc = json.loads(cache_file.read_text(encoding="utf-8"))
            res = (base64.b64decode(doc["blob"]), {k: int(v) for k, v in doc["symbols"].items()})
            _MECH_CACHE[key] = res
            return res
        except (OSError, ValueError, KeyError):
            pass

    def run(tool, *arguments):
        try:
            result = subprocess.run([prefix + tool, *map(str, arguments)], capture_output=True,
                                    text=True, timeout=120)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise BuildError(f"{tool} failed: {error}")
        require(result.returncode == 0 and not result.stderr.strip(),
                f"compiling mechanics failed:\n{result.stderr[-4000:]}")
        return result.stdout

    with tempfile.TemporaryDirectory() as work:
        work = Path(work)
        (work / "link.ld").write_text(
            f"SECTIONS {{ . = {address:#x}; .blob : {{ KEEP(*(.mech_config)) *(.text*) *(.rodata*) *(.glue*) "
            "*(.v4_bx) } .bad : { *(.data*) *(.bss*) *(COMMON) } "
            "/DISCARD/ : { *(.ARM.exidx*) *(.ARM.attributes) *(.comment) } }\n")
        elf, image = work / "mechanics.elf", work / "mechanics.bin"
        # libgcc supplies only the indirect-call veneers (_call_via_rX).
        run("gcc", *MECH_CFLAGS, "-DMECH_GBA", "-nostdlib", "-I", MECH_DIR, "-T", work / "link.ld",
            "-Wl,--build-id=none", "-o", elf, *(MECH_DIR / name for name in MECH_SOURCES), "-lgcc")
        sections = run("objdump", "-h", elf)
        require(not any(line.split()[1:2] == [".bad"] and int(line.split()[2], 16)
                        for line in sections.splitlines() if len(line.split()) > 2),
                "mechanics must not use .data or .bss")
        run("objcopy", "-O", "binary", "-j", ".blob", elf, image)
        symbols = {}
        for line in run("nm", elf).splitlines():
            parts = line.split()
            if len(parts) == 3:
                symbols[parts[2]] = int(parts[0], 16)
        blob = image.read_bytes()
        res = (blob, symbols)
        _MECH_CACHE[key] = res
        if cache_file:
            try:
                cache_file.write_text(
                    json.dumps({"blob": base64.b64encode(blob).decode("ascii"), "symbols": symbols}),
                    encoding="utf-8",
                )
            except OSError:
                pass
        return res


def pack_mech_config(config):
    """struct MechConfig (mechanics/mechanics.h)."""
    items = bytearray(32)
    for item in config["counter_items"]:
        items[item >> 3] |= 1 << (item & 7)
    lists = (("teleporters", MECH_MAX_TELEPORTERS, "<5B", 5), ("blocks", MECH_MAX_BLOCKS, "<4B2H", 8),
             ("plates", MECH_MAX_PLATES, "<4B", 4))
    out = bytearray(struct.pack("<II32s4B", 0x4843454D, config["counter_types"], bytes(items),
                                config["rankless_type"], *(len(config[name]) for name, *_ in lists)))
    for name, maximum, layout, size in lists:
        require(len(config[name]) <= maximum, f"at most {maximum} {name} per campaign")
        if name == "blocks":
            out += bytes(-len(out) % 2)
        entries = b"".join(struct.pack(layout, c, x, y, 0, *rest) if name == "blocks"
                           else struct.pack(layout, c, x, y, *rest) for c, x, y, *rest in config[name])
        out += entries + bytes(maximum * size - len(entries))
    out += config["rankless_name"].encode("ascii").ljust(16, b"\0")
    intercepts = config.get("intercepts", [])
    require(len(intercepts) <= MECH_MAX_INTERCEPTS,
            f"at most {MECH_MAX_INTERCEPTS} stopOnEntry triggers per campaign")
    out += bytes([len(intercepts)]) + b"".join(struct.pack("<6B", *entry) for entry in intercepts)
    out += bytes(6 * (MECH_MAX_INTERCEPTS - len(intercepts)))
    footprints = config.get("footprints", [])
    require(len(footprints) <= MECH_MAX_FOOTPRINTS,
            f"at most {MECH_MAX_FOOTPRINTS} multi-tile footprint entries")
    out += bytes([len(footprints)]) + b"".join(struct.pack("<4B", *entry) for entry in footprints)
    out += bytes(4 * (MECH_MAX_FOOTPRINTS - len(footprints)))
    giants = config.get("giants", [])
    require(len(giants) <= MECH_MAX_GIANTS, f"at most {MECH_MAX_GIANTS} giant map sprites")
    out += bytes([len(giants)])
    out += bytes(-len(out) % 4)
    out += b"".join(struct.pack("<BBH3I", sprite, size, 0, *frames) for sprite, size, frames in giants)
    out += bytes(16 * (MECH_MAX_GIANTS - len(giants)))
    return bytes(out)


class Mechanics:
    """The compiled hooks of one build and the settings they read."""

    def __init__(self, rom, campaign, items):
        self.rom = rom
        start = (rom.cursor + 3) & ~3
        code, self.symbols = compile_mechanics(GBA + start)
        self.address = rom.alloc(code)
        self.size = len(code)
        self.config = {"counter_types": MECH_COUNTER_ANY, "counter_items": [], "rankless_type": RANKLESS_TYPE,
                       "rankless_name": "Arcane", "teleporters": [], "blocks": [], "plates": [],
                       "intercepts": [], "footprints": [], "giants": []}
        self.rankless_items = []
        self.footprints = []  # footprint_table(), known before the chapters are built
        self.destructibles = []
        self.hooks = []
        self._settings(campaign.get("mechanics") or {}, items)
        self._install_hooks()
        self._install_menu()

    def thumb(self, name):
        require(name in self.symbols, f"mechanics symbol {name} is missing")
        return self.symbols[name] | 1

    def _settings(self, settings, items):
        require(isinstance(settings, dict) and set(settings) <= {"counterRule", "ranklessWeapon"},
                "campaign.json: mechanics may hold counterRule and ranklessWeapon")

        def item_id(key):
            require(key in items, f"campaign.json: unknown item {key!r}")
            number = items[key]["id"]
            require(0 < number < 0xBD, f"campaign.json: item {key!r} is not a vanilla item")
            return number

        rule = settings.get("counterRule")
        if rule is not None:
            require(isinstance(rule, dict) and set(rule) <= {"types", "items"},
                    "campaign.json: counterRule may hold types and items")
            types = rule.get("types", [])
            require(all(t in WEAPON_TYPES for t in types),
                    f"campaign.json: counterRule types are {', '.join(WEAPON_TYPES)}")
            self.config["counter_types"] = sum(1 << WEAPON_TYPES[t] for t in set(types))
            self.config["counter_items"] = sorted({item_id(k) for k in rule.get("items", [])})

        rankless = settings.get("ranklessWeapon")
        if rankless is None:
            return
        require(isinstance(rankless, dict) and set(rankless) <= {"items", "name", "icon"},
                "campaign.json: ranklessWeapon may hold items, name and icon")
        name = rankless.get("name", "Arcane")
        require(isinstance(name, str) and 0 < len(name) < 16 and all(" " <= c <= "~" for c in name),
                "campaign.json: ranklessWeapon name must be 1-15 ASCII characters")
        self.config["rankless_name"] = name
        art = rankless.get("icon", RANKLESS_ICON_ART)
        require(len(art) == 16 and all(len(row) == 16 and all(c in "0123456789abcdef" for c in row)
                                       for row in art),
                "campaign.json: ranklessWeapon icon must be 16 rows of 16 hex digits")
        # 16x16 4bpp: four 8x8 tiles, the left pixel in the low nibble.
        icon = bytes(int(art[ty + y][tx + x + 1] + art[ty + y][tx + x], 16)
                     for ty in (0, 8) for tx in (0, 8) for y in range(8) for x in range(0, 8, 2))
        self.rom.data[ITEM_ICONS + RANKLESS_ICON * 128:ITEM_ICONS + (RANKLESS_ICON + 1) * 128] = icon
        for key in rankless.get("items", []):
            number = item_id(key)
            record = ITEM_TABLE + number * ITEM_SIZE
            attributes = self.rom.u32(record + 8)
            require(attributes & IA_WEAPON and not attributes & IA_LOCK_ANY,
                    f"campaign.json: rankless item {key!r} must be an unlocked weapon")
            self.rom.data[record + 7] = RANKLESS_TYPE
            self.rom.data[record + 0x1D] = RANKLESS_ICON
            self.rankless_items.append(number)

    def _install_hooks(self):
        for name, offset, vanilla in MECH_HOOKS:
            expected = bytes.fromhex(vanilla)
            require(self.rom.base[offset:offset + len(expected)] == expected,
                    f"{name}: unexpected code at {offset:#x}")
            require(self.rom.data[offset:offset + len(expected)] == expected,
                    f"{name}: {offset:#x} is already patched")
            target = self.thumb(name)
            if len(expected) == 8:  # ldr r3, [pc, #0]; bx r3; .word target
                patch = struct.pack("<2HI", 0x4B00, 0x4718, target)
            else:  # four arguments: go through r12 and keep r3
                patch = struct.pack("<6HI", 0xB408, 0x4B02, 0x469C, 0xBC08, 0x4760, 0x46C0, target)
            self.rom.data[offset:offset + len(patch)] = patch
            self.hooks.append({"name": name, "kind": "entry", "address": GBA + offset,
                               "target": target, "original": vanilla.replace(" ", "")})

    def _install_menu(self):
        """Extend the unit action menu; the new commands hide themselves when unusable."""
        rom = self.rom
        entries = []
        offset = UNIT_MENU_ITEMS
        while any(rom.data[offset:offset + MENU_ITEM_SIZE]):
            entries.append(bytes(rom.data[offset:offset + MENU_ITEM_SIZE]))
            offset += MENU_ITEM_SIZE
        require(entries and rom.u32(UNIT_MENU_DEF + 8) == GBA + UNIT_MENU_ITEMS, "unexpected unit menu")
        help_message = struct.unpack_from("<H", entries[-1], 6)[0]  # Wait's
        added = []
        for label, symbol in MENU_COMMANDS:
            record = struct.pack("<IHHBB2x6I", rom.alloc(label.encode() + b"\0"), 0, help_message, 0, 0,
                                 self.thumb(symbol + "Usability"), 0, self.thumb(symbol + "Selected"), 0, 0, 0)
            added.append(record)
            self.hooks.append({"name": label, "kind": "menu", "usability": self.thumb(symbol + "Usability"),
                               "target": self.thumb(symbol + "Selected")})
        # Wait stays last.
        table = rom.alloc(b"".join(entries[:-1] + added + entries[-1:]) + bytes(MENU_ITEM_SIZE))
        _repoint_table_refs(rom, UNIT_MENU_ITEMS, table, "gUnitActionMenuItems", len(rom.data) // 8)
        for name in ("Mech_TeleportASMC", "Mech_SpawnBlocksASMC"):
            self.hooks.append({"name": name, "kind": "asmc", "target": self.thumb(name)})

    def install_intercept(self):
        """Replace the player phase's movement steps, once the chapters are known."""
        if not self.config["intercepts"]:
            return
        for name, slot, function in INTERCEPT_HOOKS:
            original = GBA + function + 1
            require(self.rom.u32(slot) == original, f"{name}: unexpected pointer at {slot:#x}")
            target = self.thumb(name)
            struct.pack_into("<I", self.rom.data, slot, target)
            self.hooks.append({"name": name, "kind": "proc", "address": GBA + slot,
                               "target": target, "original": original})

    def install_footprints(self):
        """Hook the unit map, movement, targeting and battle range for multi-tile units."""
        if not self.footprints:
            return
        self.config["footprints"] = self.footprints
        rom = self.rom

        def patch(name, offset, vanilla, code):
            expected = bytes.fromhex(vanilla)
            require(rom.base[offset:offset + len(expected)] == expected,
                    f"{name}: unexpected code at {offset:#x}")
            require(rom.data[offset:offset + len(expected)] == expected,
                    f"{name}: {offset:#x} is already patched")
            rom.data[offset:offset + len(code)] = code
            self.hooks.append({"name": name, "kind": "footprint", "address": GBA + offset,
                               "target": self.thumb(name), "original": vanilla})

        for name, offset, vanilla in FOOTPRINT_HOOKS:
            target = self.thumb(name)
            code = (struct.pack("<2HI", 0x4B00, 0x4718, target) if len(vanilla) == 16 else
                    struct.pack("<6HI", 0xB408, 0x4B02, 0x469C, 0xBC08, 0x4760, 0x46C0, target))
            patch(name, offset, vanilla, code)
        for offset, vanilla, resume in FOOTPRINT_RANGE_SITES:
            # bl veneer; b resume; nop; veneer: ldr r3, [pc, #0]; bx r3; .word helper
            branch = 0xE000 | (resume - (offset + 8)) // 2
            code = struct.pack("<6HI", 0xF000, 0xF802, branch, 0x46C0, 0x4B00, 0x4718,
                               self.thumb("Hook_BattleRange"))
            patch("Hook_BattleRange", offset, vanilla, code)

    def install_giants(self, giants):
        """Draw 48x48 and 64x64 map sprites: replace the standing sprite OAM routine."""
        if not giants:
            return
        require(len(giants) <= MECH_MAX_GIANTS, f"at most {MECH_MAX_GIANTS} giant map sprites")
        self.config["giants"] = giants
        name, offset, vanilla = GIANT_HOOK
        expected = bytes.fromhex(vanilla)
        require(self.rom.base[offset:offset + 8] == expected == self.rom.data[offset:offset + 8],
                f"{name}: unexpected code at {offset:#x}")
        target = self.thumb(name)
        self.rom.data[offset:offset + 8] = struct.pack("<2HI", 0x4B00, 0x4718, target)
        self.hooks.append({"name": name, "kind": "giant", "address": GBA + offset,
                           "target": target, "original": vanilla})

    def remap_chapter(self, source, target):
        """quick_boot copied chapter slot `source` over `target`."""
        for name in ("teleporters", "blocks", "plates", "intercepts"):
            self.config[name] = [(target if e[0] == source else e[0], *e[1:])
                                 for e in self.config[name] if e[0] != target]

    def write_config(self):
        packed = pack_mech_config(self.config)
        at = self.address - GBA
        size_at = self.symbols["gMechConfigSize"] - GBA
        require(self.symbols["gMechConfig"] == self.address and self.rom.u32(size_at) == len(packed),
                "struct MechConfig and pack_mech_config disagree")
        self.rom.data[at:at + len(packed)] = packed

    def manifest(self):
        return {"address": self.address, "size": self.size, "config_size": len(pack_mech_config(self.config)),
                "counter_eligible": {"type_mask": self.config["counter_types"],
                                     "items": self.config["counter_items"]},
                "rankless": {"type": RANKLESS_TYPE, "icon": RANKLESS_ICON,
                             "name": self.config["rankless_name"], "items": self.rankless_items},
                "teleporters": [dict(zip(("rom_chapter", "ax", "ay", "bx", "by"), e))
                                for e in self.config["teleporters"]],
                "push_blocks": [dict(zip(("rom_chapter", "x", "y", "tile", "floor_tile"), e))
                                for e in self.config["blocks"]],
                "pressure_plates": [dict(zip(("rom_chapter", "x", "y", "flag"), e))
                                    for e in self.config["plates"]],
                "destructibles": self.destructibles,
                "footprints": [dict(zip(("character", "class", "width", "height"), e))
                               for e in self.config["footprints"]],
                "giants": [{"sprite": sprite, "size": size, "frames": list(frames)}
                           for sprite, size, frames in self.config["giants"]],
                "intercepts": [dict(zip(("rom_chapter", "x1", "y1", "x2", "y2", "flag"), e))
                               for e in self.config["intercepts"]]}


class Chapter:
    def __init__(self, rom, chapter, units, items, messages, scenes=None, mechanics=None,
                 tilesets=None):
        self.rom, self.data = rom, chapter
        spec = chapter.get("map")
        ids = spec.get("tileset") if isinstance(spec, dict) else None
        #: The custom tileset of the map (fe8_tileset.build), or None.
        self.tileset = (tilesets or {}).get(tuple(ids.get(r) for r in fe8_tileset.ROLES)) \
            if isinstance(ids, dict) else None
        self.mechanics = mechanics
        self.has_blocks = False
        self.map_changes = []
        self.units, self.items, self.messages = units, items, messages
        self.name = chapter["id"]
        self.slot = chapter["rom_chapter"]
        require(0 <= self.slot < CHAPTER_COUNT, f"{self.name}: bad rom_chapter")
        self.record = CHAPTER_TABLE + self.slot * CHAPTER_SIZE
        self.flags = chapter.get("flags", {})
        require(all(7 < f < 40 for f in self.flags.values()), f"{self.name}: flags must be 8..39")
        self.groups = {}
        self.scenes = scenes  # RPGScript sources of the project, or None

    def flag(self, name):
        require(name in self.flags, f"{self.name}: unknown flag {name!r}")
        return self.flags[name]

    def check_tile(self, x, y):
        width, height = self.data["map"]["width"], self.data["map"]["height"]
        require(0 <= x < width and 0 <= y < height, f"{self.name}: ({x},{y}) is off the map")

    def terrain(self, x, y):
        spec = self.data["map"]
        return self.tileset_terrain()[spec["legend"][spec["rows"][y][x]] >> 2]

    def build_map(self):
        spec = self.data["map"]
        width, height = spec["width"], spec["height"]
        require(15 <= width <= 64 and 10 <= height <= 64, f"{self.name}: map must be 15x10..64x64")
        # The native engine compiles in the chapter table, so the tileset must be the slot's own.
        ids = self.rom.data[self.record + 4:self.record + 8]
        own = dict(zip(("obj1", "obj2", "palette", "config"), ids))
        # Custom tilesets patch the record instead, so any slot may use one.
        require(self.tileset is not None or spec["tileset"] == own,
                f"{self.name}: tileset must be {own} for rom_chapter {self.slot}")
        rows, legend = spec["rows"], spec["legend"]
        require(len(rows) == height and all(len(r) == width for r in rows),
                f"{self.name}: map rows do not match {width}x{height}")
        require(all(c in legend for r in rows for c in r), f"{self.name}: tile missing from legend")
        tiles = [legend[c] for row in rows for c in row]
        require(all(0 <= t < 4096 and t % 4 == 0 for t in tiles), f"{self.name}: bad tile value")
        if self.mechanics is not None:
            self.build_features_of_map(tiles)
        return struct.pack(f"<BB{len(tiles)}H", width, height, *tiles)

    def tileset_terrain(self):
        if self.tileset is not None:
            return self.tileset["config"][0x2000:0x2400]
        config_id = self.rom.data[self.record + 7]
        config = lz77_decompress(self.rom.data, self.rom.u32(ASSET_TABLE + 4 * config_id) - GBA)
        return config[0x2000:0x2400]

    def tile_of(self, terrain, preferred, label):
        """A tile value of the chapter's tileset with the wanted terrain."""
        terrains = self.tileset_terrain()
        if preferred is not None:
            require(type(preferred) is int and 0 <= preferred < 4096 and preferred % 4 == 0,
                    f"{self.name}: bad {label} tile {preferred!r}")
            return preferred
        for wanted in terrain:
            if wanted in terrains:
                return terrains.index(wanted) * 4
        raise BuildError(f"{self.name}: the tileset has no {label} tile; name one in the map")

    def build_features_of_map(self, tiles):
        """Teleporters, push blocks, pressure plates and destructibles of floor 0."""
        spec, mechanics = self.data["map"], self.mechanics
        width, height = spec["width"], spec["height"]
        taken = set()

        def spot(entry, label, claim=True):
            require(isinstance(entry, dict), f"{self.name}: bad {label}")
            x, y = entry.get("x"), entry.get("y")
            require(type(x) is int and type(y) is int, f"{self.name}: {label} needs x and y")
            self.check_tile(x, y)
            if claim:
                require((x, y) not in taken, f"{self.name}: two special tiles at ({x},{y})")
                taken.add((x, y))
            return x, y

        for pair in spec.get("teleporters", []):
            floors = {pair[end].get("floor", 0) for end in ("a", "b")}
            if floors != {0}:
                continue  # multi-floor maps are not compiled yet
            a, b = spot(pair["a"], "teleporter"), spot(pair["b"], "teleporter")
            mechanics.config["teleporters"].append((self.slot, *a, *b))

        blocks = [b for b in spec.get("pushBlocks", []) if b.get("floor", 0) == 0]
        if blocks:
            floor = spec.get("floorTile")
            if floor is None:
                floor = max(sorted(set(tiles)), key=tiles.count)
            for block in blocks:
                x, y = spot(block, "push block")
                tile = block.get("tile")
                if tile is None and tiles[y * width + x] == floor:
                    tile = self.tile_of((TERRAIN_PILLAR, TERRAIN_WALL, TERRAIN_PEAK), None, "push block")
                if tile is not None:
                    tiles[y * width + x] = self.tile_of((), tile, "push block")
                require(tiles[y * width + x] != floor, f"{self.name}: a push block looks like the floor")
                # The game would give these terrains their own HP at the block's first tile.
                require(self.tileset_terrain()[tiles[y * width + x] >> 2] not in (TERRAIN_WALL_DAMAGED, TERRAIN_SNAG),
                        f"{self.name}: a push block cannot use a destructible tile")
                mechanics.config["blocks"].append((self.slot, x, y, tiles[y * width + x], floor))
            require(sum(b[0] == self.slot for b in mechanics.config["blocks"]) <= MECH_MAX_BLOCKS,
                    f"{self.name}: too many push blocks")
            self.has_blocks = True

        for plate in spec.get("plates", []):
            x, y = spot(plate, "pressure plate", claim=False)
            flag = self.flag(plate["flag"])
            mechanics.config["plates"].append((self.slot, x, y, flag))

        hit_points = set()
        for wall in spec.get("destructibles", []):
            x, y = spot(wall, "destructible")
            tile = self.tile_of((TERRAIN_WALL_DAMAGED, TERRAIN_SNAG), wall.get("tile"), "destructible")
            terrain = self.tileset_terrain()[tile >> 2]
            require(terrain in (TERRAIN_WALL_DAMAGED, TERRAIN_SNAG),
                    f"{self.name}: a destructible tile needs cracked wall or snag terrain")
            # A cracked wall under another one is part of it and gets no HP of its own.
            require(terrain != TERRAIN_WALL_DAMAGED or y == 0
                    or self.tileset_terrain()[tiles[(y - 1) * width + x] >> 2] != terrain,
                    f"{self.name}: destructible walls cannot be stacked")
            rubble = self.tile_of((TERRAIN_RUBBLE, TERRAIN_PLAINS), wall.get("rubble"), "rubble")
            tiles[y * width + x] = tile
            self.map_changes.append((x, y, rubble))
            if "hp" in wall:
                require(type(wall["hp"]) is int and 1 <= wall["hp"] <= 99, f"{self.name}: wall hp must be 1..99")
                hit_points.add(wall["hp"])
            mechanics.destructibles.append({"rom_chapter": self.slot, "x": x, "y": y,
                                            "tile": tile, "rubble": rubble})
        require(len(hit_points) <= 1, f"{self.name}: a chapter has one wall HP")
        if self.map_changes:
            # Chapter record mapCrackedWallHeath (snags always have 20 HP).
            if hit_points or not self.rom.data[self.record + 0x2C]:
                self.rom.data[self.record + 0x2C] = min(hit_points, default=20)

    def build_map_changes(self):
        """struct MapChange {s8 id; u8 x, y, w, h; u16 const *tiles} list, ended by id -1."""
        blob = bytearray()
        for number, (x, y, rubble) in enumerate(self.map_changes):
            blob += struct.pack("<5B3xI", number, x, y, 1, 1, self.rom.alloc(struct.pack("<H", rubble)))
        return self.rom.alloc(bytes(blob) + b"\xff" + bytes(11))

    def unit_group(self, name):
        if name in self.groups:
            return self.groups[name]["address"]
        if name == "player":
            placements, allegiance = self.data["units"]["player"], 0
        else:
            require(name in self.data["waves"], f"{self.name}: unknown unit group {name!r}")
            placements, allegiance = self.data["waves"][name], 2
        require(placements, f"{self.name}: unit group {name!r} is empty")
        blob = bytearray()
        item_uses = []
        unit_bonuses = []
        for place in placements:
            require(place["unit"] in self.units, f"{self.name}: unknown unit {place['unit']!r}")
            unit = self.units[place["unit"]]
            self.check_tile(place["x"], place["y"])
            if self.mechanics is not None:
                width, height = unit_footprint(self.mechanics.footprints, unit)
                self.check_tile(place["x"] + width - 1, place["y"] + height - 1)
            items = [self.items[i]["id"] for i in unit.get("items", [])]
            require(all(i < 0xBD for i in items),
                    f"{self.name}: unit {place['unit']!r} carries a net-new item, which is not compiled yet")
            ai = unit.get("ai", [0, 0, 0, 0])
            require(len(items) <= 4 and len(ai) == 4, f"{self.name}: bad items or ai")
            for slot_key, uses in unit.get("itemUses", {}).items():
                slot = int(slot_key)
                if 0 <= slot < len(items) and isinstance(uses, int) and 1 <= uses <= 255:
                    item_uses.append((unit["character"], slot, items[slot], uses))
            bonuses = place.get("bonuses")
            if isinstance(bonuses, dict):
                deltas = [int(bonuses.get(k, 0)) for k in ("hp", "pow", "skl", "spd", "def", "res", "lck", "con")]
                if any(d != 0 for d in deltas):
                    require(all(-30 <= d <= 30 for d in deltas),
                            f"{self.name}: unit {place['unit']!r} bonuses must be -30..30")
                    unit_bonuses.append((unit["character"], place["x"], place["y"], *deltas))
            unit_faction = place.get("faction", unit.get("faction"))
            unit_allegiance = {"player": 0, "npc": 1, "enemy": 2}.get(unit_faction, allegiance)
            unit_level = place.get("level", unit["level"])
            require(isinstance(unit_level, int) and 1 <= unit_level <= 20,
                    f"{self.name}: unit {place['unit']!r} level must be 1..20")
            flags = unit_allegiance << 1 | unit_level << 3
            drop_bit = (1 << 13) if (place.get("drop") or unit.get("drop")) else 0
            spawn = place.get("spawn")
            delay = place.get("delay", 0)
            if spawn is not None:
                require(isinstance(spawn, list) and len(spawn) == 2
                        and all(type(v) is int for v in spawn),
                        f"{self.name}: unit {place['unit']!r} spawn must be [x, y]")
                sx, sy = spawn
                self.check_tile(sx, sy)
                require(type(delay) is int and 0 <= delay <= 0xFFFF,
                        f"{self.name}: unit {place['unit']!r} delay must be 0..65535")
                speed = place.get("speed", 0)
                require(type(speed) is int and 0 <= speed <= 255,
                        f"{self.name}: unit {place['unit']!r} speed must be 0..255")
                # 8-byte struct REDA: x:6, y:6, flags:6, pad:6, a(speed):8, b(0xFFFF):16, delayFrames:16
                reda_word = (place["x"] & 0x3F) | ((place["y"] & 0x3F) << 6) | ((speed & 0xFF) << 24)
                reda_addr = self.rom.alloc(struct.pack("<IHH", reda_word, 0xFFFF, delay))
                reda_count = 1
            else:
                sx, sy = place["x"], place["y"]
                reda_count, reda_addr = 0, 0
            blob += struct.pack("<BBBBHBBI4B4B", unit["character"], unit["class"], 0, flags,
                                sx | sy << 6 | drop_bit, 0, reda_count, reda_addr,
                                *(items + [0] * (4 - len(items))), *ai)
        blob += bytes(20)
        address = self.rom.alloc(bytes(blob))
        asmc = build_item_uses_asmc(self.rom, item_uses) if item_uses else None
        bonuses_asmc = build_unit_bonuses_asmc(self.rom, unit_bonuses) if unit_bonuses else None
        self.groups[name] = {"address": address, "count": len(placements),
                             "item_uses_asmc": asmc, "bonuses_asmc": bonuses_asmc}
        return address

    def compile_script(self, name, guard_flag=None):
        scene = self.scene_scripts.get(name)
        require(scene is not None or name in self.data.get("scripts", {}),
                f"{self.name}: unknown script {name!r}")
        code = []
        if guard_flag is not None:
            # The victory guard. The engine queues every matching event before running
            # any, so "all enemies defeated" can be queued behind the ambush that is about
            # to load them: check the flag AND the live enemy count when the script runs.
            # Both checks write slot C; slot 0 is always 0; label 0 is the exit.
            code += command(EV_EVCHECK, 1, guard_flag)
            code += command(EV_BRANCH, 0, 0, [0x0C])      # BEQ: flag not set
            code += command(EV_CHECKVARIOUS, 4)
            code += command(EV_BRANCH, 1, 0, [0x0C])      # BNE: enemies alive
        exit_label = command(EV_LABEL, 0, 0) if guard_flag is not None else []
        prep_call = (command(EV_CALL, 0, 0, [EVENT_SCRIPT_PREP_SCREEN])
                     if name == "opening" and self.data.get("prepScreen") else [])
        if scene is not None:
            # If a chapter's openingScript is a dialogue helper that does not explicitly
            # call +loadUnits(player), load player units first so the chapter has a party.
            auto_load = self.opening_asmc(name)
            if name == "opening" and self.data.get("openingScript") and self.data.get("units", {}).get("player"):
                expanded = self.compiler._expand_calls(scene.body, {scene.name})
                has_load = any(
                    n.kind == "command" and n.name == "loadUnits" and n.args
                    and rpgscript_fe8.unquote(n.args[0]) == "player"
                    for n in expanded
                )
                if not has_load:
                    auto_load += command(EV_LOADUNIT, 0, 1, [self.unit_group("player")])
                    auto_load += command(EV_ENUN)
                    asmc = self.groups["player"].get("item_uses_asmc")
                    if asmc is not None:
                        auto_load += command(EV_ASMC, 0, 0, [asmc | 1])
                    basmc = self.groups["player"].get("bonuses_asmc")
                    if basmc is not None:
                        auto_load += command(EV_ASMC, 0, 0, [basmc | 1])
            words, _ = self.compiler.compile(scene, auto_load + code, exit_label + prep_call)
            self.scenes.check(self.compiler)
            return self.rom.words(words)
        code += self.opening_asmc(name)
        for step in self.data["scripts"][name]:
            require(len(step) == 1, f"{self.name}: script step needs exactly one command: {step}")
            (op, value), = step.items()
            if op == "load":
                code += command(EV_LOADUNIT, 0, 1, [self.unit_group(value)])
                code += command(EV_ENUN)
                asmc = self.groups[value].get("item_uses_asmc")
                if asmc is not None:
                    code += command(EV_ASMC, 0, 0, [asmc | 1])
                basmc = self.groups[value].get("bonuses_asmc")
                if basmc is not None:
                    code += command(EV_ASMC, 0, 0, [basmc | 1])
            elif op == "say":
                require(value in self.messages, f"{self.name}: unknown dialogue {value!r}")
                code += command(EV_SETTEXTTYPE)
                code += command(EV_DISPLAYTEXT, 0, self.messages[value])
                code += command(EV_ENDTEXT)
                code += command(EV_DISPLAYTEXT, 2)
            elif op == "camera":
                self.check_tile(*value)
                code += command(EV_CAMERA, 0, value[0] | value[1] << 8)
            elif op == "sleep":
                code += command(EV_STALL, 0, value)
            elif op == "set_flag":
                code += command(EV_EVSET, 9, self.flag(value))
            elif op == "teleport":
                require(self.mechanics is not None, f"{self.name}: no mechanics")
                code += command(EV_ASMC, 0, 0, [self.mechanics.thumb("Mech_TeleportASMC")])
            elif op == "return_to_title":
                code += command(EV_CHANGECHAPTER, 0, 0)
            else:
                raise BuildError(f"{self.name}: unknown script command {op!r}")
        code += exit_label
        code += prep_call
        code += command(EV_END)
        return self.rom.words(code)

    def opening_asmc(self, name):
        if name != "opening" or not self.has_blocks:
            return []
        return command(EV_ASMC, 0, 0, [self.mechanics.thumb("Mech_SpawnBlocksASMC")])

    def load_scenes(self):
        """The chapter's own .rpgscript file overrides JSON scripts of the same name."""
        self.scene_scripts, self.compiler = {}, None
        if self.scenes is None:
            return []
        own, helpers = self.scenes.chapter(self.data)
        context = self.scenes.context(self.name)
        context.units.update({k.lower(): v for k, v in self.units.items()})
        context.flags = dict(self.flags)
        context.waves = {"player", *self.data.get("waves", {})}
        context.map_size = (self.data["map"]["width"], self.data["map"]["height"])
        for mk in self.data["map"].get("markers", []):
            if isinstance(mk, dict) and isinstance(mk.get("name"), str) and isinstance(mk.get("x"), int) and isinstance(mk.get("y"), int):
                context.markers[mk["name"].strip().lower()] = (mk["x"], mk["y"])
        self.compiler = rpgscript_fe8.Compiler(context, helpers, self)
        self.scene_scripts = {("opening" if s.trigger == "load" else s.name): s for s in own}
        require(len(self.scene_scripts) == len(own), f"{self.name}: two #load@ or opening scripts")
        opening_fn = self.data.get("openingScript")
        if opening_fn:
            target = next((s for s in own if s.name == opening_fn), None) or helpers.get(opening_fn)
            require(target is not None,
                    f"{self.name}: openingScript {opening_fn!r} not found in any scripts/*.rpgscript file")
            self.scene_scripts["opening"] = target
        return own

    def message(self, raw):
        return self.scenes.message(raw)

    def take_item_asmc(self):
        return self.scenes.take_item_asmc()

    def build(self):
        rom = self.rom
        own_scenes = self.load_scenes()
        map_address = rom.alloc(lz77(self.build_map()))
        scripts = {}

        def script(name, guard=None):
            if name not in scripts:
                scripts[name] = self.compile_script(name, guard)
            return scripts[name]

        opening = script("opening")
        turn, location, misc, triggers = [], [], [], []
        used = {"opening"}
        for scene in own_scenes:
            if not scene.trigger or not scene.args:
                continue
            kind, number, packed = rpgscript_fe8.check_trigger(self.compiler, scene) or (None, 0, 0)
            self.scenes.check(self.compiler)
            address = script(scene.name)
            used.add(scene.name)
            head = number << 16
            if kind == "area":
                misc += [LIST_AREA | head, address, packed]
            elif kind == "action":
                x, y = packed & 0xFF, packed >> 8
                require(self.terrain(x, y) in VISITABLE_TERRAIN,
                        f"{self.name}: #action@{scene.name} must be on a house or village tile")
                location += [LIST_LOCA | head, address, packed | TILE_COMMAND_VISIT << 16]
            else:
                turn += [LIST_TURN, address, packed]
            triggers.append({"type": kind, "script": scene.name, "event": address})
        for trigger in self.data.get("triggers", []):
            head = self.flag(trigger["flag"]) << 16
            address = script(trigger["script"])
            if trigger["type"] == "area":
                x1, y1, x2, y2 = trigger["rect"]
                self.check_tile(x1, y1)
                self.check_tile(x2, y2)
                misc += [LIST_AREA | head, address, x1 | y1 << 8 | x2 << 16 | y2 << 24]
                stop = trigger.get("stopOnEntry", False)
                require(isinstance(stop, bool), f"{self.name}: stopOnEntry must be true or false")
                if stop:
                    require(x1 <= x2 and y1 <= y2, f"{self.name}: a stopOnEntry rect is [x1, y1, x2, y2]")
                    require(self.mechanics is not None, f"{self.name}: no mechanics")
                    self.mechanics.config["intercepts"].append(
                        (self.slot, x1, y1, x2, y2, self.flag(trigger["flag"])))
            elif trigger["type"] == "switch":
                self.check_tile(trigger["x"], trigger["y"])
                # The unit menu only offers Visit on these terrains.
                require(self.terrain(trigger["x"], trigger["y"]) in VISITABLE_TERRAIN,
                        f"{self.name}: a switch must be on a house or village tile")
                location += [LIST_LOCA | head, address,
                             trigger["x"] | trigger["y"] << 8 | TILE_COMMAND_VISIT << 16]
            else:
                raise BuildError(f"{self.name}: unknown trigger type {trigger['type']!r}")
            triggers.append(dict(trigger, event=address))

        for plate in self.data["map"].get("plates", []):
            if "script" not in plate:
                continue
            require("doneFlag" in plate and plate["doneFlag"] != plate["flag"],
                    f"{self.name}: a plate script needs its own doneFlag")
            address = script(plate["script"])
            misc += [LIST_FLAG | self.flag(plate["doneFlag"]) << 16, address, self.flag(plate["flag"])]
            triggers.append(dict(plate, type="plate", event=address))
        misc += [LIST_FLAG, EVENT_SCRIPT_GAME_OVER, EVFLAG_GAMEOVER]
        victory = self.data["victory"]
        require(victory["type"] == "defeat_all", f"{self.name}: unsupported victory type")
        # "No enemies alive" is already true on an enemy-less map, so the victory script
        # guards itself. The entry stays last: an entry with flag 0 shadows everything after it.
        ending = script(victory["script"], self.flag(victory["requires_flag"]))
        misc += [LIST_FLAG, ending, EVFLAG_DEFEAT_ALL]

        used |= {victory["script"], *(t["script"] for t in self.data.get("triggers", []))}
        used |= {p["script"] for p in self.data["map"].get("plates", []) if "script" in p}
        for scene in own_scenes:
            if scene.trigger and scene.trigger != "load" and scene.name not in used:
                self.scenes.warnings.append(
                    f"{scene.file}:{scene.line}: #{scene.trigger}@{scene.name} has no arguments "
                    "and no chapter trigger uses it, so it never runs")

        empty = rom.words([LIST_END])
        players = self.unit_group("player")
        lists = {"turn": rom.words(turn + [LIST_END]) if turn else empty, "character": empty,
                 "location": rom.words(location + [LIST_END]),
                 "misc": rom.words(misc + [LIST_END])}
        group = rom.words([
            lists["turn"], lists["character"], lists["location"], lists["misc"],
            empty, empty, empty,          # unit selected / destination / moved
            rom.words([0]),               # tutorial
            rom.words([0, 0]), rom.words([0, 0]),  # traps, hard-mode traps
            players, players,
            0, 0, 0, 0, 0, 0,             # skirmish groups
            opening, ending])

        layout_id = rom.data[self.record + 8]
        changes_id = rom.data[self.record + 11]
        events_id = rom.data[self.record + 0x74]
        rom.repoint("gChapterDataAssetTable", ASSET_TABLE, layout_id, map_address)
        rom.repoint("gChapterDataAssetTable", ASSET_TABLE, changes_id,
                    self.build_map_changes())
        rom.repoint("gChapterDataAssetTable", ASSET_TABLE, events_id, group)
        return {"rom_chapter": self.slot, "flags": self.flags, "map": map_address,
                "events": group, "event_lists": lists, "unit_groups": self.groups,
                "scripts": scripts, "triggers": triggers}


def build_text(rom, text, units):
    """Repoint message table entries. Returns ({string key: msg id}, {dialogue key: msg id})."""
    codes = huffman_codes(rom)
    used = {}

    def put(key, msg, raw):
        require(0 < msg < 0xD4B, f"text {key}: message id out of range")
        require(msg not in used, f"text {key}: message id {msg} already used by {used.get(msg)}")
        used[msg] = key
        rom.repoint("gMsgTable", MSG_TABLE, msg, rom.alloc(huffman_encode(codes, raw + b"\0")))
        return msg

    strings = {k: put(k, v["msg"], text_bytes(v["text"])) for k, v in text["strings"].items()}
    dialogue = {}
    for key, entry in text["dialogue"].items():
        require(entry["speaker"] in units and "portrait" in units[entry["speaker"]],
                f"text {key}: speaker needs a portrait in units.json")
        face = units[entry["speaker"]]["portrait"]
        require(all(page.count("\n") < 2 and all(len(line) <= 34 for line in page.split("\n"))
                    for page in entry["pages"]),
                f"text {key}: a page is at most 2 lines of 34 characters")
        # [OpenMidLeft][LoadFace id][OpenMidLeft] page [A][NL] page [A]
        # The newline after [A] matters: without it the box is sized across both pages.
        raw = bytes([0x09, 0x10, face, 0x01, 0x09])
        raw += b"\x03\x01".join(text_bytes(page) for page in entry["pages"]) + b"\x03"
        dialogue[key] = put(key, entry["msg"], raw)
    return strings, dialogue


class Scenes:
    """The project's .rpgscript files and the message ids their dialogue takes."""

    def __init__(self, rom, project, base_rom, used_messages):
        self.rom, self.project = rom, project
        self.codes = huffman_codes(rom)
        self.free = (m for m in rpgscript_fe8.SCRIPT_MESSAGES if m not in used_messages)
        self.messages, self.warnings, self.global_flags = {}, [], None
        self.speakers = rpgscript_fe8.vanilla_speakers(base_rom)
        self.files = {}
        for path in rpgscript_fe8.script_files(project):
            scripts, diagnostics = rpgscript_fe8.parse(rpgscript_fe8.read_script(path), path.name)
            require(not diagnostics, "\n".join(map(str, diagnostics)))
            self.files[path.stem] = scripts

    def context(self, chapter_id):
        context = rpgscript_fe8.project_context(self.project, self.speakers, chapter_id)
        if self.global_flags is None:  # one allocation shared by every chapter
            self.global_flags = context.global_flags
        context.global_flags = self.global_flags
        return context

    def chapter(self, data):
        """(the chapter's scripts, {name: script} callable from them)."""
        stem = rpgscript_fe8.chapter_file(data["id"], data)
        require("rpgscript" not in data or stem in self.files,
                f"{data['id']}: no scripts/{stem}.rpgscript")
        own = self.files.get(stem, [])
        helpers = {s.name: s for name, scripts in self.files.items() if name != stem
                   for s in scripts if not s.trigger}
        helpers.update({s.name: s for s in own})
        return own, helpers

    def message(self, raw):
        if raw not in self.messages:
            msg = next(self.free, None)
            require(msg is not None, "too much script dialogue (no spare message ids)")
            self.rom.repoint("gMsgTable", MSG_TABLE, msg,
                             self.rom.alloc(huffman_encode(self.codes, raw + b"\0")))
            self.messages[raw] = msg
        return self.messages[raw]

    def take_item_asmc(self):
        """Position-independent Thumb-1 ASMC: removes first item matching slot 3 from unit in slot 1."""
        addr = getattr(self, "_take_item_asmc", None)
        if addr is None:
            blob = bytes.fromhex(
                "18470f4b30b518680e4bfff7f9ff00280ed00500ff2400210b4b1b681e352340"
                "4a00aa5a22409a4205d1084bfff7e8ff30bc01bc004701310529f1d1f8e7c046"
                "bc0400039d820108c404000385940108"
            )
            addr = (self.rom.alloc(blob) + 2) | 1  # entry point after 2-byte _bx_r3 veneer
            self._take_item_asmc = addr
        return addr

    def check(self, compiler):
        errors = [str(d) for d in compiler.diagnostics if d.severity == "error"]
        require(not errors, "\n".join(errors))
        for entry in compiler.diagnostics:
            if str(entry) not in self.warnings:
                self.warnings.append(str(entry))


def bps_number(value):
    out = bytearray()
    while True:
        low = value & 0x7F
        value >>= 7
        if value == 0:
            out.append(0x80 | low)
            return bytes(out)
        out.append(low)
        value -= 1


def make_bps(source, target):
    require(len(source) == len(target), "source and target sizes differ")
    ranges = []  # differing [start, end) runs, merged across gaps shorter than 8 bytes
    for block in range(0, len(target), 4096):
        if source[block:block + 4096] == target[block:block + 4096]:
            continue
        for i in range(block, min(block + 4096, len(target))):
            if source[i] != target[i]:
                if ranges and i - ranges[-1][1] < 8:
                    ranges[-1][1] = i + 1
                else:
                    ranges.append([i, i + 1])
    patch = bytearray(b"BPS1" + bps_number(len(source)) + bps_number(len(target)) + bps_number(0))
    position = 0
    for start, end in ranges:
        if start > position:
            patch += bps_number((start - position - 1) << 2)           # SourceRead
        patch += bps_number((end - start - 1) << 2 | 1) + target[start:end]  # TargetRead
        position = end
    if position < len(target):
        patch += bps_number((len(target) - position - 1) << 2)
    patch += struct.pack("<II", zlib.crc32(source), zlib.crc32(target))
    patch += struct.pack("<I", zlib.crc32(patch))
    return bytes(patch)


def check_terrains(entries):
    """Validate {terrain id (decimal string): overrides}; returns {int id: overrides}."""
    require(isinstance(entries, dict), "terrains must be an object")
    groups = {g[0] for g in MOVE_GROUPS}
    result = {}
    for key, entry in entries.items():
        require(isinstance(key, str) and key.isdigit() and str(int(key)) == key
                and int(key) <= TERRAIN_MAX_ID, f"bad terrain id {key!r} (0..{TERRAIN_MAX_ID})")
        number = int(key)
        label = f"terrain {number:#04x}"
        require(isinstance(entry, dict), f"{label}: expected an object")
        allowed = {"name", "def", "avo", "res", "costs"}
        if number >= TERRAIN_COUNT:
            allowed.add("base")
            require("name" in entry, f"{label}: a new terrain needs a name")
        require(set(entry) <= allowed, f"{label}: unknown fields {sorted(set(entry) - allowed)}")
        if "name" in entry:
            name = entry["name"]
            require(isinstance(name, str) and name.strip() == name and 1 <= len(name) <= 16
                    and all(" " <= c <= "~" for c in name), f"{label}: name must be 1-16 ASCII characters")
        for stat in BONUS_TABLES:
            if stat in entry:
                require(type(entry[stat]) is int and -100 <= entry[stat] <= 100,
                        f"{label}: {stat} must be -100..100")
        if "base" in entry:
            require(type(entry["base"]) is int and 0 <= entry["base"] < TERRAIN_COUNT,
                    f"{label}: base must be a vanilla terrain id")
        costs = entry.get("costs", {})
        require(isinstance(costs, dict) and set(costs) <= groups, f"{label}: unknown movement group")
        require(all(type(c) is int and (c == -1 or 1 <= c <= 15) for c in costs.values()),
                f"{label}: movement cost must be 1..15, or -1 for impassable")
        result[number] = entry
    return result


def build_terrains(rom, terrains, used_messages):
    """Compile terrain overrides and net-new terrains. Returns a manifest for hooks.json."""
    if not terrains:
        return {"count": TERRAIN_COUNT, "names": {}, "code_patches": []}
    count = max(TERRAIN_COUNT, max(terrains) + 1)

    # Vanilla terrains: edit the existing tables.
    for number, entry in terrains.items():
        if number >= TERRAIN_COUNT:
            continue
        for stat, (ground, _) in BONUS_TABLES.items():
            if stat in entry:
                struct.pack_into("<b", rom.data, ground + number, entry[stat])
        for group, _, tables in MOVE_GROUPS:
            if group in entry.get("costs", {}):
                for table in tables:
                    struct.pack_into("<b", rom.data, table + number, entry["costs"][group])

    # Names: give each renamed or new terrain a spare message.
    spare = (m for m in SPARE_MESSAGES if m not in used_messages)
    codes = huffman_codes(rom)
    names = {}
    for number, entry in sorted(terrains.items()):
        if "name" not in entry:
            continue
        msg = next(spare, None)
        require(msg is not None, "too many renamed or new terrains (no spare message ids)")
        rom.repoint("gMsgTable", MSG_TABLE, msg,
                    rom.alloc(huffman_encode(codes, text_bytes(entry["name"]) + b"\0")))
        names[number] = msg
    name_table = list(struct.unpack_from(f"<{TERRAIN_COUNT}H", rom.data, TERRAIN_NAME_TABLE))
    name_table += [name_table[0]] * (count - TERRAIN_COUNT)
    for number, msg in names.items():
        name_table[number] = msg
    name_blob = struct.pack(f"<{count}H", *name_table)
    if count == TERRAIN_COUNT:
        rom.data[TERRAIN_NAME_TABLE:TERRAIN_NAME_TABLE + len(name_blob)] = name_blob
        return {"count": count, "names": names, "code_patches": []}

    # Net-new ids: move every referenced table to free space, extended to `count`.
    offsets = [TERRAIN_NAME_TABLE, *range(TERRAIN_TABLES, TERRAIN_TABLES_END, TERRAIN_COUNT)]
    references = {GBA + offset: [] for offset in offsets}
    for at, (word,) in enumerate(struct.iter_unpack("<I", rom.base)):
        if word in references:
            references[word].append(at * 4)

    def relocate(offset, blob):
        if references[GBA + offset]:
            address = rom.alloc(blob)
            for at in references[GBA + offset]:
                struct.pack_into("<I", rom.data, at, address)

    relocate(TERRAIN_NAME_TABLE, name_blob)
    group_of = {table: group for group, _, tables in MOVE_GROUPS for table in tables}
    ground = {tables[0]: stat for stat, tables in BONUS_TABLES.items()}
    fliers = {tables[1] for tables in BONUS_TABLES.values()}
    movement_end = BONUS_TABLES["avo"][0]
    for offset in offsets[1:]:
        table = bytearray(rom.data[offset:offset + TERRAIN_COUNT])
        for number in range(TERRAIN_COUNT, count):
            entry = terrains.get(number)
            source = (entry or {}).get("base", 1)  # plains
            if offset < movement_end:  # tables outside the groups move like foot units
                cost = (entry or {}).get("costs", {}).get(group_of.get(offset, "foot"), 1)
                value = (cost if entry else -1) & 0xFF
            elif offset in ground:
                value = (entry or {}).get(ground[offset], 0) & 0xFF
            elif offset in fliers or offset in HEAL_TABLES:
                value = 0
            else:  # battle ground and background graphics
                value = table[source]
            table.append(value)
        relocate(offset, bytes(table))

    patches = []
    for offset, register in MOVE_LOOP_BOUNDS:
        require(rom.base[offset:offset + 2] == bytes((TERRAIN_COUNT - 1, 0x28 | register)),
                f"unexpected code at {offset:#x}")
        rom.data[offset] = count - 1
        patches.append(GBA + offset)
    return {"count": count, "names": names, "code_patches": patches}


def config_assets(data):
    """Asset table indexes of the tileset configs used by the chapter table."""
    return {data[CHAPTER_TABLE + i * CHAPTER_SIZE + 7] for i in range(CHAPTER_COUNT)}


def build_tileset_configs(rom, project, terrains):
    """Apply projects' metatile -> terrain overrides. Returns the changed config asset ids."""
    merged = {}
    for path in sorted((project / "tilesets").glob("*.json")):
        doc = read_json(path)
        overrides = doc.get("terrain", {})
        if not overrides:
            continue
        config = doc.get("config")
        require(config in config_assets(rom.base), f"{path.name}: unknown tileset config {config!r}")
        for key, terrain in overrides.items():
            metatile = int(key)
            require(0 <= metatile < 1024, f"{path.name}: bad metatile {key!r}")
            require(type(terrain) is int and (0 <= terrain < TERRAIN_COUNT or terrain in terrains),
                    f"{path.name}: metatile {metatile} uses undefined terrain {terrain!r}")
            require(merged.setdefault(config, {}).setdefault(metatile, terrain) == terrain,
                    f"{path.name}: metatile {metatile} conflicts with another tileset sharing config {config}")
    for config, overrides in sorted(merged.items()):
        offset = rom.u32(ASSET_TABLE + 4 * config) - GBA
        require(rom.data[offset] == 0x10, f"tileset config {config} is not LZ77 data")
        blob = bytearray(lz77_decompress(rom.data, offset))
        for metatile, terrain in overrides.items():
            blob[0x2000 + metatile] = terrain
        rom.repoint("gChapterDataAssetTable", ASSET_TABLE, config, rom.alloc(lz77(bytes(blob))))
    return sorted(merged)


def build_tileset_palettes(rom, project):
    """Repoint customized 160-color (320-byte BGR555) tileset palettes in gChapterDataAssetTable."""
    directory = project / "tilesets"
    if not directory.is_dir():
        return []
    merged = {}
    for path in sorted(directory.glob("*.json")):
        data = read_json(path)
        palette = data.get("palette")
        if not palette:
            continue
        asset_id = data.get("paletteAsset")
        require(type(asset_id) is int and 1 <= asset_id < 256,
                f"{path.name}: paletteAsset must be 1..255")
        require(isinstance(palette, list) and len(palette) == 160
                and all(type(c) is int and 0 <= c <= 0x7FFF for c in palette),
                f"{path.name}: palette must be 160 BGR555 integers")
        merged[asset_id] = palette
    for asset_id, palette in sorted(merged.items()):
        blob = struct.pack("<160H", *palette)
        rom.repoint("gChapterDataAssetTable", ASSET_TABLE, asset_id, rom.alloc(blob))
    return sorted(merged)


def _repoint_table_refs(rom, old_offset, new_addr, label, scan_end=CODE_SCAN_END // 4):
    """Replace 4-byte-aligned code pointers to `GBA + old_offset` with `new_addr`."""
    needle = struct.pack("<I", GBA + old_offset)
    found = 0
    for off in range(0, scan_end * 4, 4):
        if rom.data[off:off + 4] == needle:
            struct.pack_into("<I", rom.data, off, new_addr)
            rom.repointed.append({"table": label, "index": found, "entry": GBA + off,
                                  "old": GBA + old_offset, "new": new_addr})
            found += 1
    require(found > 0, f"could not locate ROM references to {label}")


def build_unit_bonuses_asmc(rom, entries):
    """Allocate a small Thumb-1 ASMC that applies per-map stat bonuses to loaded units.

    `entries` is a list of (char_id, x, y, hp, pow, skl, spd, def, res, lck, con).
    Matches units in gUnitArray (0x0202BE4C, 132 x 0x48 bytes) by char_id and (xPos, yPos)
    and adds the signed deltas to maxHP/curHP (+0x12/+0x13) and pow..con (+0x14..+0x1A).
    """
    table = b"".join(struct.pack("<3B8bx", *e) for e in entries) + bytes(12)
    table_addr = rom.alloc(table)
    code = struct.pack(
        "<50HII",
        0xB5F0,  # 0x00: push {r4-r7, lr}
        0x4C19,  # 0x02: ldr  r4, [pc, #0x64]  -> pool[1] @ 0x68 (table_addr)
        0x7825,  # 0x04: outer: ldrb r5, [r4, #0] (char_id)
        0x2D00,  # 0x06: cmp  r5, #0
        0xD02B,  # 0x08: beq  done (0x62)
        0x4816,  # 0x0A: ldr  r0, [pc, #0x58]  -> pool[0] @ 0x64 (0x0202BE4C)
        0x2184,  # 0x0C: mov  r1, #132
        0x6802,  # 0x0E: scan: ldr r2, [r0, #0] (pCharacterData)
        0x2A00,  # 0x10: cmp  r2, #0
        0xD021,  # 0x12: beq  next_unit (0x58)
        0x7913,  # 0x14: ldrb r3, [r2, #4] (number)
        0x42AB,  # 0x16: cmp  r3, r5
        0xD11E,  # 0x18: bne  next_unit (0x58)
        0x7C02,  # 0x1A: ldrb r2, [r0, #0x10] (xPos)
        0x7863,  # 0x1C: ldrb r3, [r4, #1]    (target x)
        0x429A,  # 0x1E: cmp  r2, r3
        0xD11A,  # 0x20: bne  next_unit (0x58)
        0x7C42,  # 0x22: ldrb r2, [r0, #0x11] (yPos)
        0x78A3,  # 0x24: ldrb r3, [r4, #2]    (target y)
        0x429A,  # 0x26: cmp  r2, r3
        0xD116,  # 0x28: bne  next_unit (0x58)
        0x2603,  # 0x2A: mov  r6, #3
        0x57A3,  # 0x2C: ldrsb r3, [r4, r6]   (hp delta)
        0x7C82,  # 0x2E: ldrb r2, [r0, #0x12] (maxHP)
        0x18D2,  # 0x30: add  r2, r2, r3
        0x2A01,  # 0x32: cmp  r2, #1
        0xDA00,  # 0x34: bge  +0
        0x2201,  # 0x36: mov  r2, #1
        0x7482,  # 0x38: strb r2, [r0, #0x12]
        0x74C2,  # 0x3A: strb r2, [r0, #0x13] (curHP = maxHP)
        0x2604,  # 0x3C: mov  r6, #4
        0x57A3,  # 0x3E: stat_loop: ldrsb r3, [r4, r6]
        0x1C37,  # 0x40: mov  r7, r6
        0x3710,  # 0x42: add  r7, #0x10       (0x14..0x1A: pow..con)
        0x57C2,  # 0x44: ldrsb r2, [r0, r7]
        0x18D2,  # 0x46: add  r2, r2, r3
        0x2A00,  # 0x48: cmp  r2, #0
        0xDA00,  # 0x4A: bge  +0
        0x2200,  # 0x4C: mov  r2, #0
        0x55C2,  # 0x4E: strb r2, [r0, r7]
        0x3601,  # 0x50: add  r6, #1
        0x2E0B,  # 0x52: cmp  r6, #11
        0xDBF3,  # 0x54: blt  stat_loop (0x3E)
        0xE002,  # 0x56: b    next_entry (0x5E)
        0x3048,  # 0x58: next_unit: add r0, #0x48
        0x3901,  # 0x5A: sub  r1, #1
        0xD1D7,  # 0x5C: bne  scan (0x0E)
        0x340C,  # 0x5E: next_entry: add r4, #12
        0xE7D0,  # 0x60: b    outer (0x04)
        0xBDF0,  # 0x62: done: pop {r4-r7, pc}
        0x0202BE4C,
        table_addr,
    )
    return rom.alloc(code)


def build_item_uses_asmc(rom, entries):
    """Allocate a small Thumb-1 ASMC that patches starting item uses on loaded units.

    `entries` is a list of (char_id, slot, item_id, uses). Scans gUnitArray
    (0x0202BE4C, 132 contiguous 0x48-byte Unit structs) and writes
    `item_id | (uses << 8)` to `unit->items[slot]` (offset +0x1E).
    """
    table = b"".join(struct.pack("<4B", c, s, i, u) for c, s, i, u in entries) + bytes(4)
    table_addr = rom.alloc(table)
    code = struct.pack(
        "<26HII",
        0xB5F0,  # 0x00: push {r4-r7, lr}
        0x4C0D,  # 0x02: ldr  r4, [pc, #0x34]  -> pool[1] (table_addr)
        0x7825,  # 0x04: outer: ldrb r5, [r4, #0] (char_id)
        0x2D00,  # 0x06: cmp  r5, #0
        0xD012,  # 0x08: beq  done (0x30)
        0x480A,  # 0x0A: ldr  r0, [pc, #0x28]  -> pool[0] (0x0202BE4C)
        0x2184,  # 0x0C: mov  r1, #132
        0x6802,  # 0x0E: scan: ldr r2, [r0, #0] (pCharacterData)
        0x2A00,  # 0x10: cmp  r2, #0
        0xD008,  # 0x12: beq  next_unit (0x26)
        0x7913,  # 0x14: ldrb r3, [r2, #4] (number)
        0x42AB,  # 0x16: cmp  r3, r5
        0xD105,  # 0x18: bne  next_unit (0x26)
        0x7862,  # 0x1A: ldrb r2, [r4, #1] (slot)
        0x0052,  # 0x1C: lsl  r2, r2, #1
        0x321E,  # 0x1E: add  r2, #0x1E (offsetof(Unit, items))
        0x8863,  # 0x20: ldrh r3, [r4, #2] (item_id | uses << 8)
        0x5283,  # 0x22: strh r3, [r0, r2]
        0xE002,  # 0x24: b    next_entry (0x2C)
        0x3048,  # 0x26: next_unit: add r0, #0x48
        0x3901,  # 0x28: sub  r1, #1
        0xD1F0,  # 0x2A: bne  scan (0x0E)
        0x3404,  # 0x2C: next_entry: add r4, #4
        0xE7E9,  # 0x2E: b    outer (0x04)
        0xBDF0,  # 0x30: done: pop {r4-r7, pc}
        0x46C0,  # 0x32: nop (4-byte align pool)
        0x0202BE4C,
        table_addr,
    )
    return rom.alloc(code)


def build_characters(rom, project, used_messages):
    """Patch CHARACTER_TABLE in-place from project/characters.json."""
    path = project / "characters.json"
    if not path.is_file():
        return {"characters": [], "messages": {}}
    entries = read_json(path).get("characters", {})
    if not entries:
        return {"characters": [], "messages": {}}

    spare_pool = [*SPARE_MESSAGES, *range(0x910, 0xB00)]
    spare = (m for m in spare_pool if m not in used_messages)
    codes = huffman_codes(rom)
    messages = {}
    built = []

    def alloc_msg(text_str, label):
        msg = next(spare, None)
        require(msg is not None, f"{label}: no spare message ids left")
        rom.repoint("gMsgTable", MSG_TABLE, msg,
                    rom.alloc(huffman_encode(codes, text_bytes(text_str) + b"\0")))
        return msg

    base_stat_keys = ("hp", "pow", "skl", "spd", "def", "res", "lck", "con")
    growth_keys = ("hp", "pow", "skl", "spd", "def", "res", "lck")

    for key, entry in sorted(entries.items(), key=lambda p: int(p[0])):
        require(str(key).isdigit(), f"characters.json: invalid character id {key!r}")
        cid = int(key)
        require(1 <= cid <= CHARACTER_COUNT, f"characters.json: id {cid} must be 1..{CHARACTER_COUNT}")
        record = CHARACTER_TABLE + (cid - 1) * CHARACTER_SIZE
        if "name" in entry:
            msg = alloc_msg(entry["name"], f"character {cid} name")
            struct.pack_into("<H", rom.data, record + 0x00, msg)
            messages[f"{cid}:name"] = msg
        if "description" in entry:
            msg = alloc_msg(entry["description"], f"character {cid} description")
            struct.pack_into("<H", rom.data, record + 0x02, msg)
            messages[f"{cid}:desc"] = msg
        if "defaultClass" in entry:
            rom.data[record + 0x05] = entry["defaultClass"] & 0xFF
        if "portraitId" in entry:
            struct.pack_into("<H", rom.data, record + 0x06, entry["portraitId"])
        if "affinity" in entry:
            rom.data[record + 0x09] = entry["affinity"] & 0xFF
        if "baseLevel" in entry:
            struct.pack_into("<b", rom.data, record + 0x0B, entry["baseLevel"])
        if "baseStats" in entry:
            for idx, stat in enumerate(base_stat_keys):
                if stat in entry["baseStats"]:
                    struct.pack_into("<b", rom.data, record + 0x0C + idx, entry["baseStats"][stat])
        if "weaponRanks" in entry:
            ranks = entry["weaponRanks"]
            require(isinstance(ranks, list) and len(ranks) == 8, f"character {cid}: weaponRanks must have 8 entries")
            for idx, rank in enumerate(ranks):
                rom.data[record + 0x14 + idx] = rank & 0xFF
        if "growths" in entry:
            for idx, stat in enumerate(growth_keys):
                if stat in entry["growths"]:
                    rom.data[record + 0x1C + idx] = entry["growths"][stat] & 0xFF
        if "attributes" in entry:
            struct.pack_into("<I", rom.data, record + 0x28, entry["attributes"])
        built.append(cid)
    return {"characters": built, "messages": messages}


def parse_footprint(value, label):
    require(isinstance(value, list) and len(value) == 2
            and all(type(n) is int and 1 <= n <= MECH_MAX_FOOTPRINT_SIZE for n in value),
            f"{label}: footprint must be [width, height], each 1..{MECH_MAX_FOOTPRINT_SIZE}")
    return tuple(value)


def unit_footprint(entries, unit):
    """(width, height) of a unit template under footprint_table entries."""
    size = (1, 1)
    for character, class_id, width, height in entries:
        if class_id == unit.get("class") and character in (0, unit.get("character")):
            size = (width, height)
            if character:
                break
    return size


def footprint_table(project, units):
    """Footprints of classes.json and units.json as (character, class, width, height) entries.

    Character 0 covers a whole class. A unit template that differs from its class gets its
    own entry, so templates sharing a character and class must agree. Empty when every unit
    is 1x1, which leaves the game untouched.
    """
    classes = {}
    path = project / "classes.json"
    if path.is_file():
        for key, entry in read_json(path).get("classes", {}).items():
            if "footprint" in entry:
                require(str(key).isdigit() and 1 <= int(key) <= CLASS_COUNT, f"classes.json: bad class {key!r}")
                classes[int(key)] = parse_footprint(entry["footprint"], f"class {key}")
    templates = {}
    for key, unit in sorted(units.items()):
        pair = (unit.get("character"), unit.get("class"))
        if not all(type(n) is int and 0 < n < 256 for n in pair):
            require("footprint" not in unit, f"unit {key}: a footprint needs a character and class")
            continue
        size = (parse_footprint(unit["footprint"], f"unit {key}") if "footprint" in unit
                else classes.get(pair[1], (1, 1)))
        require(templates.setdefault(pair, (size, key))[0] == size,
                f"units {templates[pair][1]} and {key} share a character and class but not a footprint")
    entries = [(0, class_id, *size) for class_id, size in sorted(classes.items()) if size != (1, 1)]
    entries += [(character, class_id, *size) for (character, class_id), (size, _) in sorted(templates.items())
                if size != classes.get(class_id, (1, 1))]
    return entries if any(w > 1 or h > 1 for *_, w, h in entries) else []


def assign_battle_anims(rom, project, record, assigned, label):
    """Give a class its own copy of its BattleAnimDef list with some ids replaced.

    `assigned` maps the slot number in the vanilla list to a battle animation id.
    """
    address = rom.u32(record + 0x34)
    require(GBA < address < GBA + len(rom.data), f"{label}: class has no battle animation list")
    start = address - GBA
    end = start
    while rom.u32(end):
        end += 4
    blob = bytearray(rom.data[start:end + 4])
    custom = fe8_banim.anim_dirs(project)
    for slot, anim_id in assigned.items():
        require(str(slot).isdigit() and int(slot) < (end - start) // 4,
                f"{label}: no battle animation slot {slot}")
        require(type(anim_id) is int and (1 <= anim_id <= fe8_banim.VANILLA_COUNT or anim_id in custom),
                f"{label}: battle animation {anim_id} does not exist (add battle_anims/{anim_id}/)")
        struct.pack_into("<H", blob, 4 * int(slot) + 2, anim_id)
    struct.pack_into("<I", rom.data, record + 0x34, rom.alloc(bytes(blob)))


def build_classes(rom, project, used_messages):
    """Patch CLASS_TABLE in-place from project/classes.json."""
    path = project / "classes.json"
    if not path.is_file():
        return {"classes": [], "messages": {}}
    entries = read_json(path).get("classes", {})
    if not entries:
        return {"classes": [], "messages": {}}

    spare_pool = [*SPARE_MESSAGES, *range(0x910, 0xB00)]
    spare = (m for m in spare_pool if m not in used_messages)
    codes = huffman_codes(rom)
    messages = {}
    built = []

    def alloc_msg(text_str, label):
        msg = next(spare, None)
        require(msg is not None, f"{label}: no spare message ids left")
        rom.repoint("gMsgTable", MSG_TABLE, msg,
                    rom.alloc(huffman_encode(codes, text_bytes(text_str) + b"\0")))
        return msg

    base_keys = ("hp", "pow", "skl", "spd", "def", "res", "con", "mov")
    max_keys = ("hp", "pow", "skl", "spd", "def", "res", "con")
    growth_keys = ("hp", "pow", "skl", "spd", "def", "res", "lck")
    promo_keys = ("hp", "pow", "skl", "spd", "def", "res")

    for key, entry in sorted(entries.items(), key=lambda p: int(p[0])):
        require(str(key).isdigit(), f"classes.json: invalid class id {key!r}")
        cid = int(key)
        require(1 <= cid <= CLASS_COUNT, f"classes.json: id {cid} must be 1..{CLASS_COUNT}")
        record = CLASS_TABLE + (cid - 1) * CLASS_SIZE
        if "name" in entry:
            msg = alloc_msg(entry["name"], f"class {cid} name")
            struct.pack_into("<H", rom.data, record + 0x00, msg)
            messages[f"cls:{cid}:name"] = msg
        if "description" in entry:
            msg = alloc_msg(entry["description"], f"class {cid} description")
            struct.pack_into("<H", rom.data, record + 0x02, msg)
            messages[f"cls:{cid}:desc"] = msg
        if "promotion" in entry:
            rom.data[record + 0x05] = entry["promotion"] & 0xFF
        if "spriteId" in entry:
            rom.data[record + 0x06] = entry["spriteId"] & 0xFF
        if "slowWalking" in entry:
            rom.data[record + 0x07] = entry["slowWalking"] & 0xFF
        if "defaultPortrait" in entry:
            struct.pack_into("<H", rom.data, record + 0x08, entry["defaultPortrait"])
        if "baseStats" in entry:
            for idx, stat in enumerate(base_keys):
                if stat in entry["baseStats"]:
                    struct.pack_into("<b", rom.data, record + 0x0B + idx, entry["baseStats"][stat])
        if "maxStats" in entry:
            for idx, stat in enumerate(max_keys):
                if stat in entry["maxStats"]:
                    rom.data[record + 0x13 + idx] = entry["maxStats"][stat] & 0xFF
        if "growths" in entry:
            for idx, stat in enumerate(growth_keys):
                if stat in entry["growths"]:
                    rom.data[record + 0x1B + idx] = entry["growths"][stat] & 0xFF
        if "promoGains" in entry:
            for idx, stat in enumerate(promo_keys):
                if stat in entry["promoGains"]:
                    struct.pack_into("<b", rom.data, record + 0x22 + idx, entry["promoGains"][stat])
        if "battleAnims" in entry:
            assign_battle_anims(rom, project, record, entry["battleAnims"], f"class {cid}")
        if "attributes" in entry:
            struct.pack_into("<I", rom.data, record + 0x28, entry["attributes"])
        if "weaponRanks" in entry:
            ranks = entry["weaponRanks"]
            require(isinstance(ranks, list) and len(ranks) == 8, f"class {cid}: weaponRanks must have 8 entries")
            for idx, rank in enumerate(ranks):
                rom.data[record + 0x2C + idx] = rank & 0xFF
        built.append(cid)
    return {"classes": built, "messages": messages}


def build_item_icons(rom, project):
    """Pack item icons from project/icons.json: vanilla ids in place, new ids in a copied sheet."""
    manifest_path = project / "icons.json"
    if not manifest_path.is_file():
        return []
    entries = read_json(manifest_path).get("icons", {})
    if not entries:
        return []
    palette = [rom.u16(fe8_gfx.ITEM_ICON_PALETTE + 2 * i) for i in range(16)]
    parsed = {}
    for key, meta in entries.items():
        require(str(key).isdigit(), f"icons.json: invalid icon id {key!r}")
        icon_id = int(key)
        require(icon_id <= fe8_gfx.ITEM_ICON_MAX_ID,
                f"icons.json: icon id {icon_id} must be 0..{fe8_gfx.ITEM_ICON_MAX_ID}")
        path = project / meta["file"]
        require(path.is_file(), f"icons.json: missing file {meta['file']}")
        try:
            parsed[icon_id] = fe8_gfx.pack_item_icon(path.read_bytes(), palette)["tiles_4bpp"]
        except fe8_gfx.GfxError as error:
            raise BuildError(f"item icon {icon_id}: {error}")

    size = fe8_gfx.ITEM_ICON_SIZE
    start = fe8_gfx.ITEM_ICON_TILES
    count = max(parsed) + 1
    extend = count > fe8_gfx.VANILLA_ITEM_ICONS
    if extend:
        # Copy the sheet as patched so far (the rankless weapon icon lives in it).
        sheet = bytearray(rom.data[start:start + fe8_gfx.VANILLA_ITEM_ICONS * size])
        sheet += bytes(count * size - len(sheet))
    else:
        sheet = rom.data[start:start + fe8_gfx.VANILLA_ITEM_ICONS * size]
    for icon_id, tiles in parsed.items():
        sheet[icon_id * size:(icon_id + 1) * size] = tiles

    if extend:
        address = rom.alloc(bytes(sheet))
        _repoint_table_refs(rom, start, address, "gItemIconGfx")
        for offset, vanilla, patched in ICON_TABLE_STRIDE:
            require(rom.u16(offset) == vanilla, f"unexpected icon code at {offset:#x}")
            struct.pack_into("<H", rom.data, offset, patched)
    else:
        rom.data[start:start + len(sheet)] = sheet
        address = GBA + start
    return [{"id": i, "address": address + i * size} for i in sorted(parsed)]


def build_portraits(rom, project):
    """Pack custom portraits from project/portraits.json into ROM free space."""
    manifest_path = project / "portraits.json"
    if not manifest_path.is_file():
        return []
    entries = read_json(manifest_path).get("portraits", {})
    if not entries:
        return []
    parsed = {}
    cache_dir = _build_cache_dir()
    for key, meta in entries.items():
        require(str(key).isdigit(), f"portraits.json: invalid portrait id {key!r}")
        pid = int(key)
        require(1 <= pid <= 510 and (pid & 0xFF) != 0,
                f"portraits.json: portrait id {pid} must be 1..510 (not 256)")
        mug_path = project / meta["file"]
        require(mug_path.is_file(), f"portraits.json: missing file {meta['file']}")
        mug_bytes = mug_path.read_bytes()
        mini_bytes = (project / meta["mini"]).read_bytes() if meta.get("mini") and (project / meta["mini"]).is_file() else None
        digest = hashlib.sha256(mug_bytes + b"\0" + (mini_bytes or b"")).hexdigest()[:24]
        cached = _PORTRAIT_CACHE.get(digest)
        cache_file = (cache_dir / f"portrait_{digest}.json") if cache_dir else None
        if cached is None and cache_file and cache_file.is_file():
            try:
                doc = json.loads(cache_file.read_text(encoding="utf-8"))
                cached = {k: base64.b64decode(doc[k]) for k in ("mug_lz", "mini_lz", "palette_bytes", "mouth_4bpp")}
                _PORTRAIT_CACHE[digest] = cached
            except (OSError, ValueError, KeyError):
                cached = None
        if cached is None:
            try:
                packed = fe8_gfx.pack_portrait(mug_bytes, mini_png_bytes=mini_bytes)
            except fe8_gfx.GfxError as error:
                raise BuildError(f"portrait {pid}: {error}")
            cached = {
                "mug_lz": lz77(packed["mug_4bpp"]),
                "mini_lz": lz77(packed["mini_4bpp"]),
                "palette_bytes": packed["palette_bytes"],
                "mouth_4bpp": packed["mouth_4bpp"],
            }
            _PORTRAIT_CACHE[digest] = cached
            if cache_file:
                try:
                    cache_file.write_text(
                        json.dumps({k: base64.b64encode(v).decode("ascii") for k, v in cached.items()}),
                        encoding="utf-8",
                    )
                except OSError:
                    pass
        parsed[pid] = cached

    max_id = max(parsed)
    table_base = PORTRAIT_TABLE_BASE
    if max_id > VANILLA_PORTRAITS:
        count = max(max_id, VANILLA_PORTRAITS)
        extended = bytearray((count + 1) * PORTRAIT_SIZE)
        vanilla_bytes = (VANILLA_PORTRAITS + 1) * PORTRAIT_SIZE
        extended[:vanilla_bytes] = rom.data[PORTRAIT_TABLE_BASE:PORTRAIT_TABLE_BASE + vanilla_bytes]
        new_addr = rom.alloc(bytes(extended))
        table_base = new_addr - GBA
        _repoint_table_refs(rom, PORTRAIT_TABLE_BASE, new_addr, "gPortraitData")

    built = []
    for pid, packed in sorted(parsed.items()):
        img_addr = rom.alloc(packed["mug_lz"])
        mini_addr = rom.alloc(packed["mini_lz"])
        pal_addr = rom.alloc(packed["palette_bytes"])
        mouth_addr = rom.alloc(packed["mouth_4bpp"])
        # PortraitData (28 bytes): img, imgChibi, pal, imgMouth, imgCard(0), xMouth, yMouth, xEyes, yEyes, blinkKind(6=no blink)
        record = struct.pack("<5I4bB3x", img_addr, mini_addr, pal_addr, mouth_addr, 0, 3, 5, 3, 3, 6)
        entry_off = table_base + pid * PORTRAIT_SIZE
        rom.data[entry_off:entry_off + PORTRAIT_SIZE] = record
        built.append({"id": pid, "img": img_addr, "mini": mini_addr, "palette": pal_addr})
    return built


def map_palettes(rom):
    """The FE8 unit palettes, player first."""
    return [[rom.u16(offset + 2 * i) for i in range(16)] for offset in fe8_gfx.MAP_PALETTE_OFFSETS.values()]


def build_sprites(rom, project):
    """Pack custom standing map sprites from project/sprites.json into ROM free space."""
    manifest_path = project / "sprites.json"
    if not manifest_path.is_file():
        return []
    entries = read_json(manifest_path).get("sprites", {})
    if not entries:
        return []
    player_pal, *other_pals = map_palettes(rom)
    parsed = {}
    for key, meta in entries.items():
        require(str(key).isdigit(), f"sprites.json: invalid sprite id {key!r}")
        sid = int(key)
        require(0 <= sid <= 127, f"sprites.json: sprite id {sid} must be 0..127")
        img_path = project / meta["file"]
        require(img_path.is_file(), f"sprites.json: missing file {meta['file']}")
        try:
            parsed[sid] = fe8_gfx.pack_map_sprite(
                img_path.read_bytes(), size_code=meta.get("size"), palette_bgr555=player_pal,
                alt_palettes=other_pals)
        except fe8_gfx.GfxError as error:
            raise BuildError(f"sprite {sid}: {error}")

    max_id = max(parsed)
    table_offset = MAP_SPRITE_TABLE
    if max_id >= VANILLA_SPRITES:
        count = max_id + 1
        extended = bytearray(count * 8)
        vanilla_bytes = VANILLA_SPRITES * 8
        extended[:vanilla_bytes] = rom.data[MAP_SPRITE_TABLE:MAP_SPRITE_TABLE + vanilla_bytes]
        new_addr = rom.alloc(bytes(extended))
        table_offset = new_addr - GBA
        _repoint_table_refs(rom, MAP_SPRITE_TABLE, new_addr, "gStandingMapSpriteData")

    built = []
    for sid, packed in sorted(parsed.items()):
        size = packed["size_code"]
        sheet, table_size, extra = packed["sheet_4bpp"], size, {}
        if size in fe8_gfx.GIANT_SIZES:
            # FE8's sheet buffer only holds 16x16..32x32: it keeps a small stand-in, and
            # the giant frames are drawn from ROM by the OAM hook.
            sheet, table_size = packed["fallback_4bpp"], 2
            extra = {"frames": [rom.alloc(lz77(frame)) for frame in packed["giant_frames"]]}
        sheet_addr = rom.alloc(lz77(sheet))
        entry_off = table_offset + sid * 8
        struct.pack_into("<HHI", rom.data, entry_off, 0x0002, table_size, sheet_addr)
        built.append({"id": sid, "size": size, "sheet": sheet_addr, **extra})
    return built


def build_moving_sprites(rom, project):
    """Pack custom 15-frame moving map sprites from project/sprites.json into ROM free space.

    "moving" entries are per class. A sprite entry with its own "moving" sheet
    (cloned sprites) applies to every class that uses that sprite, and wins.
    """
    manifest_path = project / "sprites.json"
    if not manifest_path.is_file():
        return []
    manifest = read_json(manifest_path)
    player_pal, *other_pals = map_palettes(rom)

    def pack(rel, label):
        img_path = project / rel
        require(img_path.is_file(), f"sprites.json moving: missing file {rel}")
        try:
            packed = fe8_gfx.pack_moving_map_sprite(img_path.read_bytes(), player_pal, alt_palettes=other_pals)
        except fe8_gfx.GfxError as error:
            raise BuildError(f"moving sprite {label}: {error}")
        return rom.alloc(lz77(packed["sheet_4bpp"]))

    def point(cid, sheet_addr):
        struct.pack_into("<I", rom.data, MOVING_MAP_SPRITE_TABLE + (cid - 1) * 8, sheet_addr)

    built = []
    for key, meta in sorted(manifest.get("moving", {}).items(), key=lambda p: int(p[0])):
        require(str(key).isdigit(), f"sprites.json moving: invalid class id {key!r}")
        cid = int(key)
        require(1 <= cid <= CLASS_COUNT, f"sprites.json moving: class id {cid} must be 1..{CLASS_COUNT}")
        sheet_addr = pack(meta["file"], f"class {cid}")
        point(cid, sheet_addr)
        built.append({"classId": cid, "sheet": sheet_addr})
    for key, meta in sorted(manifest.get("sprites", {}).items(), key=lambda p: int(p[0])):
        if not meta.get("moving"):
            continue
        sid = int(key)
        sheet_addr = pack(meta["moving"], f"sprite {sid}")
        users = [cid for cid in range(1, CLASS_COUNT + 1)
                 if rom.data[CLASS_TABLE + (cid - 1) * CLASS_SIZE + 0x06] == sid]
        for cid in users:
            point(cid, sheet_addr)
        built.append({"spriteId": sid, "classIds": users, "sheet": sheet_addr})
    return built


def quick_boot(rom, slot):
    """Playtest only: make New Game jump from chapter slot 0 straight to `slot`.

    Slot 0's opening event is replaced by MNC3 (change chapter without a save
    prompt). That leaves the screen black, so the target's opening is wrapped in
    a fade-in. Only slots 0 and 1 are always story maps; later slots depend on
    world map progress and would run skirmish events after a jump, so their
    chapter record is copied over slot 1 first. super-sacred-stones compiles the
    chapter table in and does not see that copy.
    """
    def replace_opening(chapter_slot, script):
        events_id = rom.data[CHAPTER_TABLE + chapter_slot * CHAPTER_SIZE + 0x74]
        group_at = rom.u32(rom.asset_table + 4 * events_id) - GBA
        group = list(struct.unpack_from("<20I", rom.data, group_at))
        group[18] = rom.words(script(group[18]))  # beginning scene
        rom.repoint("gChapterDataAssetTable", rom.asset_table, events_id, rom.words(group))

    replace_opening(slot, lambda original: (command(EV_FADE, 0, 16) + command(EV_CALL, 0, 0, [original])
                                            + command(EV_END)))
    if slot > 1:
        source = CHAPTER_TABLE + slot * CHAPTER_SIZE
        target = CHAPTER_TABLE + CHAPTER_SIZE
        rom.data[target:target + CHAPTER_SIZE] = rom.data[source:source + CHAPTER_SIZE]
        slot = 1
    # Match slot 0's title card to the target chapter so quick-boot doesn't flash slot 0's title.
    rom.data[CHAPTER_TABLE + 0x0E] = rom.data[CHAPTER_TABLE + slot * CHAPTER_SIZE + 0x0E]
    replace_opening(0, lambda _: command(EV_CHANGECHAPTER, 3, slot) + command(EV_END))


def _patch_play_config_byte42(rom, bit):
    """OR `bit` into gPlaySt.config byte +0x42 inside InitPlayConfig @ 0x08030D88."""
    offset, expected = 0x30D88, b"\x28\x30\x03\x40"
    require(rom.base[offset:offset + 4] == expected,
            f"unexpected InitPlayConfig code at {offset:#x}")
    cur = bytes(rom.data[offset:offset + 4])
    if cur == expected:
        rom.data[offset:offset + 4] = bytes([bit, 0x20, 0x03, 0x43])
    else:
        require(cur[1:] == b"\x20\x03\x43", f"unexpected patched InitPlayConfig code at {offset:#x}")
        rom.data[offset] = cur[0] | bit


def playtest_config(rom):
    """Patch InitPlayConfig so New Game starts with fast options.

    Sets Text Speed = Max (3), Game Speed = Fast (1), and Combat Animations = Off (1)
    in gPlaySt.config (0x0202BD30).
    """
    patches = (
        # InitPlayConfig @ 0x08030CF0:
        # 0x08030D62: mov r0, #0x20 -> mov r0, #0xE0 (textSpeed=3 | gameSpeed=1)
        (0x30D62, b"\x20\x20", b"\xE0\x20"),
        # 0x08030D68: and r2, r5 (0x7F) -> nop (keep gameSpeed=1 in bit 7)
        (0x30D68, b"\x2A\x40", b"\xC0\x46"),
    )
    for offset, expected, replacement in patches:
        require(rom.base[offset:offset + len(expected)] == expected,
                f"unexpected InitPlayConfig code at {offset:#x}")
        rom.data[offset:offset + len(replacement)] = replacement
    # 0x08030D88: animationType = 1 (Off) -> bit 1 (0x02) in config byte +0x42
    _patch_play_config_byte42(rom, 0x02)


def patch_default_detailed_forecast(rom):
    """InitPlayConfig @ 0x08030D88: default Combat Info to Detail (battleForecastType = 1 -> 0x08)."""
    _patch_play_config_byte42(rom, 0x08)


def patch_stationary_map_battle_banner(rom):
    """MapAnim_InitInfoBox @ 0x0807ABA4: keep the no-anim map-battle HUD at row 15."""
    offset, expected = 0x7ABA4, b"\xC1\x10"  # asr r1, r0, #3
    require(rom.base[offset:offset + 2] == expected,
            f"unexpected MapAnim_InitInfoBox code at {offset:#x}")
    rom.data[offset:offset + 2] = b"\x0F\x21"  # mov r1, #15


def patch_ui_polish(rom):
    """NewEfxFlashBgWhite @ 0x08053F28: soften hit flash (+4 white tint instead of solid white)."""
    offset = 0x53F28
    expected = bytes.fromhex("0120 4042 0090 0549 054A 6846 7DF0 9EFB")
    require(rom.base[offset:offset + len(expected)] == expected,
            f"unexpected NewEfxFlashBgWhite code at {offset:#x}")
    # Helper in free space (20 halfwords = 0x28 bytes, literal pool at 0x28..0x37):
    #   CpuFastSet(gPaletteBuffer=0x020228A8, gEfxPal=0x020165C8, 0x100)
    #   EfxPalWhiteInOut(gEfxPal=0x020165C8, 0, 0x20, 4)
    #   add sp, #4; pop {r4, r5}; pop {r0}; bx r0
    helper = struct.pack(
        "<20H4I",
        0x4809,  # 0x00: ldr r0, [pc, #0x24] -> pool[0] @ 0x28 (gPaletteBuffer)
        0x490A,  # 0x02: ldr r1, [pc, #0x28] -> pool[1] @ 0x2C (gEfxPal)
        0x2280,  # 0x04: mov r2, #0x80
        0x0052,  # 0x06: lsl r2, r2, #1      -> 0x100 words (PLTT_SIZE)
        0x4B09,  # 0x08: ldr r3, [pc, #0x24] -> pool[2] @ 0x30 (CpuFastSet | 1)
        0xF000, 0xF80B,  # 0x0A: bl 0x24 (bx_r3)
        0x4807,  # 0x0E: ldr r0, [pc, #0x1C] -> pool[1] @ 0x2C (gEfxPal)
        0x2100,  # 0x10: mov r1, #0
        0x2220,  # 0x12: mov r2, #0x20
        0x2304,  # 0x14: mov r3, #4          -> soft white tint
        0x4C07,  # 0x16: ldr r4, [pc, #0x1C] -> pool[3] @ 0x34 (EfxPalWhiteInOut | 1)
        0xF000, 0xF805,  # 0x18: bl 0x26 (bx_r4)
        0xB001,  # 0x1C: add sp, #4
        0xBC30,  # 0x1E: pop {r4, r5}
        0xBC01,  # 0x20: pop {r0}
        0x4700,  # 0x22: bx r0
        0x4718,  # 0x24: bx r3
        0x4720,  # 0x26: bx r4
        0x020228A8,
        0x020165C8,
        0x080D1675,
        0x0807132D,
    )
    helper_addr = rom.alloc(helper)
    # 0x08053F28 (4-byte aligned): ldr r3, [pc, #4]; bx r3; nop; nop; .word helper_addr|1
    trampoline = struct.pack("<4HI", 0x4B01, 0x4718, 0x46C0, 0x46C0, helper_addr | 1)
    rom.data[offset:offset + len(trampoline)] = trampoline


def patch_crash_guards(rom):
    """AiGetFriendZoneCombatScoreComponent @ 0x0803DFF0: bounds-check x/y before reading gBmMapUnit[y][x]."""
    offset = 0x3DFF0
    expected = struct.pack(
        "<16H",
        0x481B, 0x6801, 0x0098, 0x1840, 0x6800, 0x1880, 0x7801, 0x4647,
        0x2600, 0x5FB8, 0x4282, 0xDA11, 0x2202, 0x5EB8, 0x4283, 0xDA0D,
    )
    require(rom.base[offset:offset + len(expected)] == expected,
            f"unexpected AiGetFriendZoneCombatScoreComponent code at {offset:#x}")
    replacement = struct.pack(
        "<16H",
        0x4647,  # 0x3DFF0: mov r7, r8 (&gBmMapSize)
        0x2600,  # 0x3DFF2: mov r6, #0
        0x5FB8,  # 0x3DFF4: ldrsh r0, [r7, r6] (gBmMapSize.x)
        0x4282,  # 0x3DFF6: cmp r2, r0
        0xDA18,  # 0x3DFF8: bge 0x3E02C (continue)
        0x2602,  # 0x3DFFA: mov r6, #2
        0x5FB8,  # 0x3DFFC: ldrsh r0, [r7, r6] (gBmMapSize.y)
        0x4283,  # 0x3DFFE: cmp r3, r0
        0xDA14,  # 0x3E000: bge 0x3E02C (continue)
        0x4817,  # 0x3E002: ldr r0, [pc, #0x5C] -> 0x3E060 (&gBmMapUnit)
        0x6801,  # 0x3E004: ldr r1, [r0, #0]
        0x0098,  # 0x3E006: lsl r0, r3, #2
        0x1840,  # 0x3E008: add r0, r0, r1
        0x6800,  # 0x3E00A: ldr r0, [r0, #0]
        0x1880,  # 0x3E00C: add r0, r0, r2
        0x7801,  # 0x3E00E: ldrb r1, [r0, #0] (uid = gBmMapUnit[y][x])
    )
    rom.data[offset:offset + len(replacement)] = replacement


FEATURE_PATCHES = {
    "defaultFastConfig": playtest_config,
    "defaultDetailedForecast": patch_default_detailed_forecast,
    "stationaryMapBattleBanner": patch_stationary_map_battle_banner,
    "uiPolish": patch_ui_polish,
    "crashGuards": patch_crash_guards,
    # Tier 2: hooks compiled from tools/fe8_features_src.
    **{key: lambda rom, key=key: fe8_features.apply(rom, key, require) for key in fe8_features.FEATURES},
}


def build_features(rom, campaign):
    """Apply opt-in compile-time ROM features from campaign.json (included in MyHack.bps)."""
    raw = campaign.get("features") or {}
    require(isinstance(raw, dict), "campaign.json: features must be an object")
    enabled = []
    for key, active in sorted(raw.items()):
        require(key in FEATURE_PATCHES, f"campaign.json: unknown feature {key!r}")
        require(isinstance(active, bool), f"campaign.json: feature {key!r} must be true or false")
        if active:
            FEATURE_PATCHES[key](rom)
            enabled.append(key)
    return enabled


def build(base_rom, project, out, chapter=None, native=False, playtest=False):
    """Compile the project. `chapter` makes MyHack.gba boot New Game into that chapter.

    MyHack.bps never contains playtest patches (quick-boot or playtest options), so it
    stays distributable. `native` skips a quick boot that super-sacred-stones could not follow.
    """
    boot_chapter = chapter
    try:
        base = Path(base_rom).read_bytes()
    except OSError as error:
        raise BuildError(f"cannot read base ROM: {error} (use --base-rom or FE8_US_ROM)")
    require(hashlib.sha1(base).hexdigest() == BASE_SHA1,
            f"{base_rom} is not the clean FE8 US ROM (SHA-1 {BASE_SHA1})")
    campaign = read_json(project / "campaign.json")
    units = read_json(project / "units.json")["units"]
    items = read_json(project / "items.json")["items"]
    text = read_json(project / "text.json")
    for key, unit in units.items():
        for item in unit.get("items", []):
            require(item in items, f"unit {key}: unknown item {item!r}")

    rom = Rom(base)
    strings, dialogue = build_text(rom, text, units)
    terrain_file = project / "terrains.json"
    terrains = check_terrains(read_json(terrain_file)["terrains"]) if terrain_file.is_file() else {}
    used_messages = {entry["msg"] for group in ("strings", "dialogue") for entry in text[group].values()}
    terrain_manifest = build_terrains(rom, terrains, used_messages)
    used_messages |= set(terrain_manifest["names"].values())
    character_manifest = build_characters(rom, project, used_messages)
    used_messages |= set(character_manifest["messages"].values())
    try:
        custom_battle_anims = fe8_banim.build(rom, project)
    except fe8_banim.BanimError as error:
        raise BuildError(str(error))
    try:
        custom_effects = fe8_effects.build(rom, project)
    except fe8_effects.EffectError as error:
        raise BuildError(str(error))
    class_manifest = build_classes(rom, project, used_messages)
    used_messages |= set(class_manifest["messages"].values())
    # Before the chapters: triggers check the terrain under them.
    tileset_configs = build_tileset_configs(rom, project, terrains)
    tileset_palettes = build_tileset_palettes(rom, project)
    try:
        custom_tile_anims, tile_anim_slots = fe8_tileanim.build(rom, project)
    except fe8_tileanim.TileAnimError as error:
        raise BuildError(str(error))
    try:
        tileset_graphics, custom_tilesets, tileset_assets = fe8_tileset.build(
            rom, project, fe8_banim.lz77, set(range(TERRAIN_COUNT)) | set(terrains))
    except (fe8_tileset.TilesetError, fe8_tileanim.TileAnimError) as error:
        raise BuildError(str(error))
    tileset_warnings, clone_slots = [], {}
    custom_portraits = build_portraits(rom, project)
    custom_sprites = build_sprites(rom, project)
    custom_moving_sprites = build_moving_sprites(rom, project)
    mechanics = Mechanics(rom, campaign, items)
    mechanics.footprints = footprint_table(project, units)
    custom_icons = build_item_icons(rom, project)  # after Mechanics, which draws into the sheet

    scenes = None
    if rpgscript_fe8.script_files(project):
        scenes = Scenes(rom, project, base_rom, used_messages)

    chapters, slots, skipped = {}, set(), []
    for chapter_id in campaign["chapters"]:
        data = read_json(project / "chapters" / f"{chapter_id}.json")
        require(data["id"] == chapter_id, f"{chapter_id}.json: id mismatch")
        # Studio chapters without a ROM slot, and cutscene-only chapters, are not compiled yet.
        if "rom_chapter" not in data or data.get("kind") == "cutscene":
            skipped.append(chapter_id)
            continue
        if isinstance(data.get("map"), str):  # Studio projects keep maps separately
            data["map"] = read_json(project / "maps" / f"{data['map']}.json")
        chapter = Chapter(rom, data, units, items, dialogue, scenes, mechanics, custom_tilesets)
        require(chapter.slot not in slots, f"{chapter_id}: rom_chapter used twice")
        slots.add(chapter.slot)
        # The slot's own title/objective messages are what both targets display.
        for field, offset in (("title", 0x70), ("objective", 0x88), ("goal", 0x8A)):
            key = data["metadata"][field]
            require(strings.get(key) == rom.u16(chapter.record + offset),
                    f"{chapter_id}: {field} string must use msg {rom.u16(chapter.record + offset)}")
        title_id = rom.base[chapter.record + 0x0E]
        title_text = text["strings"].get(data["metadata"]["title"], {}).get("text", "")
        if title_text and title_id <= 0x108:
            gfx = lz77(fe8_gfx.render_chapter_title_4bpp(rom.base, title_text))
            rom.repoint("chap_title_data", CHAP_TITLE_TABLE, title_id * 3, rom.alloc(gfx))
        chapters[chapter_id] = chapter.build()
        if chapter.tileset is not None:
            chapter.tileset["chapters"].append(chapter_id)
            if native:
                tileset_warnings.append(f"{chapter_id}: the native engine cannot load custom tilesets, "
                                        "so it keeps the slot's own graphics")
            else:
                fe8_tileset.patch_chapter(rom, chapter.slot, chapter.tileset)
                clone_slots[chapter.slot] = chapter.tileset["source"]

    mechanics.install_intercept()
    mechanics.install_footprints()
    mechanics.install_giants([(s["id"], s["size"], s["frames"]) for s in custom_sprites if "frames" in s])
    enabled_features = build_features(rom, campaign)
    mechanics.write_config()
    # Last: it copies the asset table with everything the steps above repointed. The native
    # engine does not follow a relocated table, so it keeps each chapter's own animation.
    if not native:
        try:
            fe8_tileset.retarget_anims(tile_anim_slots, clone_slots)
            fe8_tileanim.finalize(rom, tile_anim_slots, _repoint_table_refs, tileset_assets)
        except fe8_tileanim.TileAnimError as error:
            raise BuildError(str(error))
    patch = make_bps(base, bytes(rom.data))
    if (playtest or boot_chapter is not None) and "defaultFastConfig" not in enabled_features:
        playtest_config(rom)
    boot = None
    if boot_chapter is not None:
        require(boot_chapter in campaign["chapters"], f"unknown chapter {boot_chapter!r}")
        slot = chapters.get(boot_chapter, {}).get("rom_chapter")
        if slot is not None and not (native and slot > 1):
            if slot:
                quick_boot(rom, slot)
            if slot > 1:
                mechanics.remap_chapter(slot, 1)
                mechanics.write_config()
            boot = {"chapter": boot_chapter, "rom_chapter": slot}
    target = bytes(rom.data)
    hooks = {
        "format": 1,
        "campaign": campaign["name"],
        "base_sha1": BASE_SHA1,
        "rom_sha1": hashlib.sha1(target).hexdigest(),
        "free_space": {"start": GBA + FREE_START, "used": rom.cursor - FREE_START,
                       "end": GBA + FREE_END},
        "repointed": rom.repointed,
        "custom_hooks": mechanics.hooks,
        "mechanics": mechanics.manifest(),
        "terrains": terrain_manifest,
        "tileset_configs": tileset_configs,
        "tileset_palettes": tileset_palettes,
        "custom_portraits": custom_portraits,
        "custom_icons": custom_icons,
        "custom_sprites": custom_sprites,
        "custom_moving_sprites": custom_moving_sprites,
        "custom_battle_anims": custom_battle_anims,
        "custom_effects": custom_effects,
        "custom_tile_anims": custom_tile_anims,
        "tileset_graphics": tileset_graphics,
        "custom_tilesets": [{k: v for k, v in t.items() if k != "config"}
                            for t in custom_tilesets.values()],
        "custom_characters": character_manifest["characters"],
        "custom_classes": class_manifest["classes"],
        "features": enabled_features,
        "messages": {**strings, **dialogue},
        "script_messages": sorted(scenes.messages.values()) if scenes else [],
        "script_warnings": (scenes.warnings if scenes else []) + tileset_warnings,
        "chapters": chapters,
        "skipped_chapters": skipped,
        "quick_boot": boot,
    }
    out.mkdir(parents=True, exist_ok=True)
    (out / "MyHack.gba").write_bytes(target)
    (out / "MyHack.bps").write_bytes(patch)
    (out / "hooks.json").write_text(json.dumps(hooks, indent=2) + "\n", encoding="utf-8", newline="\n")
    return hooks, len(patch)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base-rom", default=os.environ.get("FE8_US_ROM") or DEFAULT_BASE_ROM)
    parser.add_argument("--project", type=Path, default=ROOT / "project")
    parser.add_argument("--out", type=Path, default=ROOT / "build")
    parser.add_argument("--chapter", help="playtest only: New Game jumps straight to this chapter id")
    parser.add_argument("--playtest", action="store_true",
                        help="playtest only: apply fast emulator options (max text/game speed, anims off)")
    args = parser.parse_args()
    try:
        hooks, patch_size = build(args.base_rom, args.project, args.out, args.chapter, playtest=args.playtest)
    except BuildError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    except (KeyError, TypeError, ValueError, struct.error) as error:
        print(f"error: invalid project data: {type(error).__name__}: {error}", file=sys.stderr)
        return 1
    print(f"built {args.out / 'MyHack.gba'}: {hooks['free_space']['used']} bytes of new data, "
          f"{len(hooks['repointed'])} repointed entries, patch {patch_size} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
