"""FE8 spell and map effects <-> Aseprite-friendly spritesheets.

An effect lives in `projects/<slug>/effects/<id>/`:
  sheet.png    indexed 16-colour grid of frames (colour 0 is transparent)
  palette.pal  JASC-PAL, used when sheet.png is saved without an indexed palette
  effect.json  template, target, frame count, per-frame durations, impact frame,
               blend mode and sound effects

A *template* is a vanilla effect whose data the engine can be repointed at:
  warp  the map warp circle (event warps and the Portal command). 32x56 frames,
        two sequences ("out" and "in"), durations are even numbers of ticks.
  fire  the battle background of the Fire and Elfire spells. 240x160 frames,
        all "near" frames (adjacent combat) followed by all "far" frames. The
        "cast" sequence must be over before the impact (CAST_MARGIN), because the
        hit background reuses the same tile memory and palette.
  fire-hit  the hit flash of the Fire spell (not Elfire). 240x160 frames, each with
        its own tile set, shown from the impact; at most HIT_TICKS ticks.

An effect replaces its `target` in game. New custom effects start with no target
(a draft) until one is assigned. Shared by server/ (export, preview) and
tools/build_rom.py (compile). Pure standard library.
"""
import argparse
import json
import re
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fe8_banim  # noqa: E402
import fe8_gfx  # noqa: E402

GBA = 0x08000000
ID_PATTERN = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")
NOP = b"\xc0\x46"  # mov r8, r8
SET_BLEND_CONFIG = 0x08001EA0
SET_SPELL_BLEND = 0x080551B0  # SpellFx_SetSomeColorEffect
# The cast background starts 1 tick after the spell and, depending on proc order,
# clears BG1 up to 2 ticks after its last step. It must do so before the impact.
CAST_MARGIN = 3
HIT_TICKS = 31  # the spell ends 33 ticks after the impact
BLEND_MODES = ("alpha", "additive", "opaque")

# Literal pool entries and instruction immediates of the vanilla code (FE8 US).
TEMPLATES = {
    "warp": {
        "name": "Warp circle (map)", "kind": "map", "frameWidth": 32, "frameHeight": 56, "columns": 8,
        "maxFrames": 16, "maxTiles": 128, "variants": ("map",), "sequences": ("out", "in"),
        "img": 0x21C48, "pal": 0x21C50, "tsa": 0x21C54,
        "vectors": {"out": 0x21CC8, "in": 0x21CC4},
        "blend_at": (0x21BFA, 0x21BFC), "hit_at": 0x21CD4,
        "sfx": {"start": (0x21BF2, 0x21BF4, 0xB4), "end": (0x21D12, 0x21D14, 0xB5)},
        "blend": {"mode": "alpha", "eva": 10, "evb": 12},
        "hitFrame": 4, "hitDelay": 0,
    },
    "fire": {
        "name": "Fire / Elfire spell background (battle)", "kind": "battle", "frameWidth": 240,
        "frameHeight": 160, "columns": 4, "maxFrames": 32, "maxTiles": 256,
        "variants": ("near", "far"), "sequences": ("cast",),
        "img": 0x5DCC0, "pal": 0x5DCBC, "lut": 0x5DCB0, "tsa_tables": {"near": 0x5DCB4, "far": 0x5DCB8},
        "blend_call": 0x5DC9E,
        "sfx": {"start": (0x5DBBC, 0x5DBC0, 0xF1), "hit": (0x5DC08, 0x5DC0C, 0xF7),
                "hitElfire": (0x5DC20, 0x5DC24, 0xF8)},
        "blend": {"mode": "additive", "eva": 16, "evb": 16},
        "hitFrame": 11, "hitDelay": 27,  # tick 52; +8 at long range
    },
    "fire-hit": {
        "name": "Fire hit flash (battle)", "kind": "battle", "frameWidth": 240, "frameHeight": 160,
        "columns": 4, "maxFrames": 32, "maxTiles": 256, "variants": ("hit",), "sequences": ("hit",),
        "lut": 0x5DE50, "tsa_tables": {"hit": 0x5DE54}, "img_table": 0x5DE58, "pal": 0x5DE5C,
        "loop": 0x5D5554,  # PROC_REPEAT function of the efxFireHITBG proc script
        "sfx": {},
        "blend": {"mode": "additive", "eva": 16, "evb": 16},
    },
}


class EffectError(ValueError):
    pass


def _require(condition, message):
    if not condition:
        raise EffectError(message)


def _word(data, at):
    return struct.unpack_from("<I", data, at)[0]


# ---------- Tiles ----------

def _decode_tile(tiles, index, hflip, vflip):
    raw = tiles[index * 32:index * 32 + 32]
    pixels = [v for byte in raw for v in (byte & 15, byte >> 4)] or [0] * 64
    rows = [pixels[y * 8:y * 8 + 8] for y in range(8)]
    if vflip:
        rows.reverse()
    return [row[::-1] for row in rows] if hflip else rows


def _draw(pixels, width, left, top, tiles, entries, columns, rows):
    """Draw a columns x rows block of TSA entries into an indexed pixel buffer."""
    for n, entry in enumerate(entries[:columns * rows]):
        tile = _decode_tile(tiles, entry & 0x3FF, entry & 0x400, entry & 0x800)
        x, y = left + n % columns * 8, top + n // columns * 8
        for row in range(8):
            start = (y + row) * width + x
            pixels[start:start + 8] = bytes(tile[row])


class _Tiles:
    """Deduplicating 4bpp tile set; tile 0 stays blank."""

    def __init__(self):
        self.data = bytearray(32)
        self.index = {bytes(64): 0}

    def add(self, block):
        key = bytes(block)
        found = self.index.get(key)
        if found is not None:
            return found
        number = len(self.data) // 32
        self.data += bytes(key[i] | key[i + 1] << 4 for i in range(0, 64, 2))
        rows = [key[y * 8:y * 8 + 8] for y in range(8)]
        for flags, variant in ((0xC00, [r[::-1] for r in rows[::-1]]), (0x800, rows[::-1]),
                               (0x400, [r[::-1] for r in rows]), (0, rows)):
            self.index[b"".join(variant)] = number | flags
        return number


# ---------- Export ----------

def _vanilla(data, template):
    """(tile data per cell, frame cells, palette, sequences) of a vanilla effect."""
    spec = TEMPLATES[template]

    def unpack(at):
        return fe8_banim.unlz77(data, _word(data, at) - GBA)

    def tsa_of(at):
        raw = unpack(at)
        return list(struct.unpack(f"<{len(raw) // 2}H", raw))

    palette = list(struct.unpack_from("<16H", data, _word(data, spec["pal"]) - GBA))
    cells = []
    if template == "warp":
        tsa = tsa_of(spec["tsa"])
        for frame in range(16):
            x, y = frame % 8 * 4, frame // 8 * 7
            cells.append([tsa[(y + row) * 32 + x + col] for row in range(7) for col in range(4)])
        sequences = {}
        for name, at in spec["vectors"].items():
            pos, steps = _word(data, at) - GBA, []
            while data[pos] != 0xFF:
                steps.append({"frame": data[pos + 1] // 7 * 8 + data[pos] // 4, "duration": 2})
                pos += 4
            sequences[name] = steps
    else:
        pos, steps = _word(data, spec["lut"]) - GBA, []
        while True:
            frame, duration = struct.unpack_from("<hH", data, pos)
            if frame < 0:
                break
            steps.append({"frame": frame, "duration": duration})
            pos += 4
        sequences = {spec["sequences"][0]: steps}
        count = max(s["frame"] for s in steps) + 1
        for variant in spec["variants"]:
            table = _word(data, spec["tsa_tables"][variant]) - GBA
            cells += [tsa_of(table + 4 * frame) for frame in range(count)]
    if "img_table" in spec:
        table = _word(data, spec["img_table"]) - GBA
        images = [unpack(table + 4 * frame) for frame in range(len(cells))]
    else:
        images = [unpack(spec["img"])] * len(cells)
    return images, cells, palette, sequences


def save_info(directory, info):
    (Path(directory) / "effect.json").write_text(json.dumps(info, indent=2) + "\n",
                                                 encoding="utf-8", newline="\n")


def export_effect(rom_data, template, directory, name=None, target=None):
    """Write sheet.png, palette.pal and effect.json of a vanilla effect."""
    _require(template in TEMPLATES, f"unknown effect template {template!r}")
    spec = TEMPLATES[template]
    images, cells, palette, sequences = _vanilla(rom_data, template)
    width, height = spec["frameWidth"], spec["frameHeight"]
    columns = spec["columns"]
    sheet_w = columns * width
    sheet_h = (len(cells) + columns - 1) // columns * height
    pixels = bytearray(sheet_w * sheet_h)
    for n, entries in enumerate(cells):
        _draw(pixels, sheet_w, n % columns * width, n // columns * height, images[n], entries,
              width // 8, height // 8)
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "sheet.png").write_bytes(fe8_banim.encode_indexed_png(
        sheet_w, sheet_h, pixels, [fe8_banim.rgb(c) for c in palette]))
    (directory / "palette.pal").write_bytes(fe8_banim.write_pal(palette))
    info = {
        "format": 1, "name": name or spec["name"], "template": template, "target": target,
        "frameWidth": width, "frameHeight": height, "columns": columns,
        "frameCount": len(cells) // len(spec["variants"]),
        "sequences": sequences,
        **{key: spec[key] for key in ("hitFrame", "hitDelay") if key in spec},
        "blend": dict(spec["blend"]),
        "sfx": {key: value[2] for key, value in spec["sfx"].items()},
    }
    save_info(directory, info)
    return info


# ---------- Load and validate ----------

def _integer(value, what, low, high):
    _require(type(value) is int and low <= value <= high, f"{what} must be an integer {low}..{high}")
    return value


def load_info(directory):
    try:
        info = json.loads((Path(directory) / "effect.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise EffectError(f"effect.json: {error}")
    _require(isinstance(info, dict) and info.get("format") == 1, "effect.json: unsupported \"format\"")
    _require(isinstance(info.get("template"), str) and info["template"] in TEMPLATES,
             f"effect.json: unknown template {info.get('template')!r}")
    _require(info.get("target") in (None, info["template"]),
             f"effect.json: target must be null or {info['template']!r}")
    return info


def _ticks(steps):
    return sum(s["duration"] for s in steps)


def hit_tick(info):
    """Tick (from the start of the first sequence) of the impact; None if the template has none."""
    spec = TEMPLATES[info["template"]]
    if "hitFrame" not in spec:
        return None
    return _ticks(info["sequences"][spec["sequences"][0]][:info["hitFrame"]]) + info["hitDelay"]


def load_effect(directory):
    """Validated effect.json plus the indexed pixels of every cell and the palette."""
    directory = Path(directory)
    info = load_info(directory)
    spec = TEMPLATES[info["template"]]
    width, height, columns = spec["frameWidth"], spec["frameHeight"], spec["columns"]
    count = _integer(info.get("frameCount"), "frameCount", 1, spec["maxFrames"])
    sequences = info.get("sequences")
    _require(isinstance(sequences, dict) and sorted(sequences) == sorted(spec["sequences"]),
             f"sequences must be {', '.join(spec['sequences'])}")
    step = 2 if info["template"] == "warp" else 1
    for name, steps in sequences.items():
        _require(isinstance(steps, list) and 1 <= len(steps) <= 64, f"sequence {name} needs 1..64 steps")
        for entry in steps:
            _require(isinstance(entry, dict), f"sequence {name}: steps must be objects")
            _integer(entry.get("frame"), f"sequence {name}: frame", 0, count - 1)
            _integer(entry.get("duration"), f"sequence {name}: duration", step, 120)
            _require(entry["duration"] % step == 0, f"sequence {name}: durations must be even")
    first = sequences[spec["sequences"][0]]
    if "hitFrame" in spec:
        _integer(info.get("hitFrame"), "hitFrame", 0, len(first) - 1)
        _integer(info.get("hitDelay"), "hitDelay", 0, 200)
    tick = hit_tick(info)
    if info["template"] == "warp":
        shortest = min(_ticks(steps) for steps in sequences.values())
        _require(1 <= tick <= min(255, shortest - 1),
                 f"the impact tick is {tick}; it must be 1..{min(255, shortest - 1)}")
    elif info["template"] == "fire":
        _require(22 <= tick <= 210, f"the impact tick is {tick}; it must be 22..210")
        _require(_ticks(first) <= tick - CAST_MARGIN,
                 f"the cast sequence lasts {_ticks(first)} ticks but the impact is at tick {tick}; it must "
                 f"end at least {CAST_MARGIN} ticks before the impact (raise hitDelay or hitFrame, or "
                 "shorten the cast)")
    else:
        _require(_ticks(first) <= HIT_TICKS,
                 f"the hit sequence lasts {_ticks(first)} ticks; the spell ends after {HIT_TICKS}")

    blend = info.get("blend")
    _require(isinstance(blend, dict) and blend.get("mode") in BLEND_MODES,
             f"blend.mode must be one of {', '.join(BLEND_MODES)}")
    if blend["mode"] == "alpha":
        _integer(blend.get("eva"), "blend.eva", 0, 16)
        _integer(blend.get("evb"), "blend.evb", 0, 16)
    sfx = info.get("sfx")
    _require(isinstance(sfx, dict) and set(sfx) <= set(spec["sfx"]),
             f"sfx keys must be among {', '.join(spec['sfx'])}")
    for key, song in sfx.items():
        if song is not None:
            _integer(song, f"sfx.{key}", 1, 255)

    try:
        palette = fe8_banim.read_pal((directory / "palette.pal").read_text(encoding="ascii", errors="replace"))
        sheet_w, sheet_h, pixels, colours = fe8_banim.load_sheet((directory / "sheet.png").read_bytes(), palette)
    except OSError as error:
        raise EffectError(str(error))
    except fe8_banim.BanimError as error:
        raise EffectError(str(error))
    total = count * len(spec["variants"])
    rows = (total + columns - 1) // columns
    _require(sheet_w == columns * width and sheet_h >= rows * height and sheet_h % height == 0,
             f"sheet.png is {sheet_w}x{sheet_h}; {total} frames need {columns * width}x{rows * height}")
    cells = []
    for n in range(total):
        left, top = n % columns * width, n // columns * height
        cells.append([bytes(pixels[(top + y) * sheet_w + left:(top + y) * sheet_w + left + width])
                      for y in range(height)])
    return {"info": info, "cells": cells, "palette": list(colours[:16]) + [0] * (16 - len(colours[:16]))}


# ---------- Compile ----------

def compile_effect(effect):
    """Uncompressed tile data and one TSA (tile | flip bits) per cell.

    The tile data is a list with one entry per cell. Templates with an image table
    build a tile set for every cell; the others share one between all cells.
    """
    spec = TEMPLATES[effect["info"]["template"]]
    per_cell = "img_table" in spec
    size = spec["maxTiles"] * 32
    tiles = _Tiles()
    images, maps = [], []

    def finish():
        used = len(tiles.data) // 32
        _require(used <= spec["maxTiles"],
                 f"sheet.png needs {used} unique 8x8 tiles{' in one frame' if per_cell else ''}; "
                 f"this effect has room for {spec['maxTiles']}")
        return bytes(tiles.data) + bytes(size - len(tiles.data))

    for cell in effect["cells"]:
        if per_cell:
            tiles = _Tiles()
        maps.append([tiles.add(b"".join(cell[y + row][x:x + 8] for row in range(8)))
                     for y in range(0, spec["frameHeight"], 8) for x in range(0, spec["frameWidth"], 8)])
        if per_cell:
            images.append(finish())
    if not per_cell:
        images = [finish()] * len(maps)
    return images, maps


def effect_dirs(project):
    """{effect id: directory} of projects/<slug>/effects/<id>/."""
    root = Path(project) / "effects"
    if not root.is_dir():
        return {}
    return {child.name: child for child in sorted(root.iterdir())
            if ID_PATTERN.fullmatch(child.name) and (child / "effect.json").is_file()}


class _Patcher:
    def __init__(self, rom, label):
        self.rom, self.label = rom, label

    def code(self, offset, expected, replacement):
        _require(self.rom.base[offset:offset + len(expected)] == expected,
                 f"{self.label}: unexpected code at {offset:#x}")
        self.rom.data[offset:offset + len(replacement)] = replacement

    def immediate(self, offset, old, new):
        """Change the 8-bit immediate of a Thumb mov/cmp instruction."""
        _require(self.rom.base[offset] == old, f"{self.label}: unexpected immediate at {offset:#x}")
        self.rom.data[offset] = new

    def literal(self, offset, address):
        self.rom.repointed.append({"table": self.label, "index": len(self.rom.repointed),
                                   "entry": GBA + offset, "old": self.rom.u32(offset), "new": address})
        struct.pack_into("<I", self.rom.data, offset, address)


def _blend_values(blend):
    return {"additive": (16, 16), "opaque": (16, 0)}.get(blend["mode"]) or (blend["eva"], blend["evb"])


def _blend_loop(rom, at, eva, evb, label):
    """Run a proc loop through a helper that applies our blend coefficients every frame."""
    original = struct.unpack_from("<I", rom.base, at)[0]
    _require(original == 0x0805DE75, f"{label}: unexpected proc script at {at:#x}")
    helper = struct.pack(
        "<22H3I",
        0xB510,          # push {r4, lr}
        0x1C04,          # mov r4, r0 (proc)
        0x4B09,          # ldr r3, =SpellFx_SetSomeColorEffect
        0xF000, 0xF80F,  # bl  bx_r3
        0x2001,          # mov r0, #1 (alpha blend)
        0x2100 | eva,    # mov r1, #eva
        0x2200 | evb,    # mov r2, #evb
        0x4B07,          # ldr r3, =SetBlendConfig
        0x469C,          # mov ip, r3
        0x2300,          # mov r3, #0 (evy)
        0xF000, 0xF808,  # bl  bx_ip
        0x1C20,          # mov r0, r4
        0x4B05,          # ldr r3, =original loop
        0xF000, 0xF803,  # bl  bx_r3
        0xBC10,          # pop {r4}
        0xBC01,          # pop {r0}
        0x4700,          # bx  r0
        0x4718,          # bx_r3: bx r3
        0x4760,          # bx_ip: bx ip
        SET_SPELL_BLEND | 1, SET_BLEND_CONFIG | 1, original)
    _Patcher(rom, label).literal(at, rom.alloc(helper) | 1)


def _inject(rom, effect, label):
    """Write one effect into `rom` (build_rom.Rom) and repoint the vanilla code at it."""
    info = effect["info"]
    template = info["template"]
    spec = TEMPLATES[template]
    patch = _Patcher(rom, label)
    images, maps = compile_effect(effect)
    if "img_table" in spec:
        image = rom.words([rom.alloc(fe8_banim.lz77(data)) for data in images])
        patch.literal(spec["img_table"], image)
    else:
        image = rom.alloc(fe8_banim.lz77(images[0]))
        patch.literal(spec["img"], image)
    patch.literal(spec["pal"], rom.alloc(struct.pack("<16H", *effect["palette"])))
    tick = hit_tick(info)
    eva, evb = _blend_values(info["blend"])

    if template == "warp":
        tsa = [0] * (32 * 14)
        for n, entries in enumerate(maps):
            x, y = n % 8 * 4, n // 8 * 7
            for row in range(7):
                tsa[(y + row) * 32 + x:(y + row) * 32 + x + 4] = entries[row * 4:row * 4 + 4]
        patch.literal(spec["tsa"], rom.alloc(fe8_banim.lz77(struct.pack(f"<{len(tsa)}H", *tsa))))
        for name, at in spec["vectors"].items():
            table = bytearray()
            for entry in info["sequences"][name]:
                frame = entry["frame"]
                table += struct.pack("<BBH", frame % 8 * 4, frame // 8 * 7, 0) * (entry["duration"] // 2)
            patch.literal(at, rom.alloc(bytes(table) + b"\xff\xff\0\0"))
        patch.immediate(spec["blend_at"][0], spec["blend"]["eva"], eva)
        patch.immediate(spec["blend_at"][1], spec["blend"]["evb"], evb)
        patch.immediate(spec["hit_at"], 8, tick)
    else:
        steps = info["sequences"][spec["sequences"][0]]
        lut = b"".join(struct.pack("<HH", e["frame"], e["duration"]) for e in steps)
        patch.literal(spec["lut"], rom.alloc(lut + struct.pack("<HH", 0xFFFF, 0)))
        count = info["frameCount"]
        for v, variant in enumerate(spec["variants"]):
            pointers = [rom.alloc(fe8_banim.lz77(struct.pack(f"<{len(m)}H", *m)))
                        for m in maps[v * count:(v + 1) * count]]
            patch.literal(spec["tsa_tables"][variant], rom.words(pointers))
    if template == "fire":
        if tick != 52:
            # Loop6C_efxFire: far attack, hit, post-hit and end ticks, near then far range.
            for offset, old, new in ((0x5DB78, 32, max(2, tick - 20)), (0x5DB7A, 52, tick),
                                     (0x5DB7C, 54, tick + 2), (0x5DB80, 85, tick + 33),
                                     (0x5DB8C, 40, max(10, tick - 12)), (0x5DB8E, 60, tick + 8),
                                     (0x5DB90, 65, tick + 13), (0x5DB94, 96, tick + 44)):
                patch.immediate(offset, old, new)
        if (eva, evb) != (16, 16):
            # Replace the tail of NewEfxFireBG: vanilla blend setup, then our coefficients.
            helper = struct.pack(
                "<16H2I",
                0x4B07,          # ldr r3, =SpellFx_SetSomeColorEffect
                0xF000, 0xF80B,  # bl  bx_r3
                0x2001,          # mov r0, #1 (alpha blend)
                0x2100 | eva,    # mov r1, #eva
                0x2200 | evb,    # mov r2, #evb
                0x4B05,          # ldr r3, =SetBlendConfig
                0x469C,          # mov ip, r3
                0x2300,          # mov r3, #0 (evy)
                0xF000, 0xF804,  # bl  bx_ip
                0xBC10,          # pop {r4}
                0xBC01,          # pop {r0}
                0x4700,          # bx  r0
                0x4718,          # bx_r3: bx r3
                0x4760,          # bx_ip: bx ip
                SET_SPELL_BLEND | 1, SET_BLEND_CONFIG | 1)
            address = rom.alloc(helper)
            at = spec["blend_call"]
            _require(rom.base[at + 4:at + 10] == bytes.fromhex("10bc01bc0047"),
                     f"{label}: unexpected code at {at + 4:#x}")
            # ldr r3, [pc, #4]; bx r3; nop; .word helper
            rom.data[at:at + 10] = struct.pack("<3HI", 0x4B01, 0x4718, 0x46C0, address | 1)

    if template == "fire-hit" and (eva, evb) != (16, 16):
        _blend_loop(rom, spec["loop"], eva, evb, label)

    for key, (move_at, call_at, vanilla) in spec["sfx"].items():
        song = info["sfx"].get(key, vanilla)
        if song is None:
            patch.code(call_at, rom.base[call_at:call_at + 4], NOP * 2)
        else:
            patch.immediate(move_at, vanilla, song)
    return {"image": image, "frames": info["frameCount"], "hitTick": tick}


def build(rom, project):
    """Compile every project effect; those with a target replace it in `rom`."""
    built, claimed = [], {}
    for effect_id, directory in effect_dirs(project).items():
        try:
            effect = load_effect(directory)
            compile_effect(effect)  # drafts must be valid too
            target = effect["info"].get("target")
            entry = {"id": effect_id, "template": effect["info"]["template"], "target": target}
            if target:
                _require(target not in claimed,
                         f"target {target!r} is already used by effect {claimed.get(target)!r}")
                claimed[target] = effect_id
                entry.update(_inject(rom, effect, f"effect:{effect_id}"))
        except EffectError as error:
            raise EffectError(f"effects/{effect_id}: {error}")
        built.append(entry)
    return built


# ---------- Studio preview ----------

def preview(directory, sequence=None, variant=None):
    """One sequence as PNG images plus per-step durations."""
    effect = load_effect(directory)
    info = effect["info"]
    spec = TEMPLATES[info["template"]]
    sequence = sequence or spec["sequences"][0]
    variant = variant or spec["variants"][0]
    _require(sequence in spec["sequences"] and variant in spec["variants"], "unknown sequence or variant")
    colours = [bytes(4)] + [bytes((*fe8_banim.rgb(c), 255)) for c in effect["palette"][1:16]]
    base = spec["variants"].index(variant) * info["frameCount"]
    images, image_of, frames = [], {}, []
    for entry in info["sequences"][sequence]:
        cell = base + entry["frame"]
        if cell not in image_of:
            image_of[cell] = len(images)
            rgba = b"".join(colours[v] for row in effect["cells"][cell] for v in row)
            images.append(fe8_gfx.encode_png(spec["frameWidth"], spec["frameHeight"], rgba))
        frames.append({"duration": entry["duration"], "image": image_of[cell]})
    return {"width": spec["frameWidth"], "height": spec["frameHeight"], "images": images,
            "frames": frames, "hitFrame": info.get("hitFrame") if "hitFrame" in spec else None}


def main():
    parser = argparse.ArgumentParser(description="Export a vanilla FE8 effect for editing.")
    parser.add_argument("template", choices=sorted(TEMPLATES))
    parser.add_argument("directory", type=Path, help="e.g. projects/<slug>/effects/<id>")
    parser.add_argument("--rom", required=True, help="clean FE8 US ROM")
    args = parser.parse_args()
    export_effect(Path(args.rom).read_bytes(), args.template, args.directory, target=args.template)
    print(f"exported {args.template} to {args.directory}")


if __name__ == "__main__":
    main()
