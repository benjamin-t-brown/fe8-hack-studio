"""FE8 battle animations <-> Aseprite-friendly spritesheets.

Export: a vanilla animation becomes one indexed 16-colour grid of 248x160
frames per mode (`melee_attack.png`, `melee_crit.png`, `stand.png`, ...; modes
with nothing drawn get none), `palette.pal` (JASC-PAL, 4 factions x 16 colours)
and `anim.json` (the 12 mode scripts; "sheets" maps mode -> PNG, and "frame"
numbers count the cells of that mode's own PNG). Older animations without
"sheets" keep a single `sheet.png` shared by all modes. Compile: each cell is sliced into OBJs,
packed into 256x64 4bpp LZ77 sheets and written back with OAM, script, palette
and a gBattleAnimTable entry. Shared by server/ (export, preview) and
tools/build_rom.py (compile). Pure standard library.

anim.json "modes" are lists of steps:
  {"frame": cell, "duration": ticks}          show a cell ("strike": true adds C01
                                              hitstop after it; "tag" is the engine's
                                              frame number byte)
  {"cmd": "0x1A"}                             FE8 command 0x850000xx
  {"raw": "0x........"}                       any other script word

melee_attack/melee_crit and their *_back layers run side by side and hang the
battle if they drift apart, so once their timing is edited the back layer takes
everything but its pictures from the front one (see _sync_layers).
"""
import base64
import difflib
import hashlib
import json
import struct
import tempfile
import zlib
from functools import lru_cache
from pathlib import Path

import fe8_gfx

GBA = 0x08000000
TABLE, ENTRY, VANILLA_COUNT = 0xC00008, 32, 201
TABLE_SITES_SCAN = 0x0E0000
MAX_ID = 511

FRAME_W, FRAME_H = 248, 160
ORIGIN_X, ORIGIN_Y = 140, 88
FACTIONS = ("player", "enemy", "npc", "other")

SHEET_TILES_W, SHEET_TILES_H = 32, 8
SHEET_BYTES = SHEET_TILES_W * SHEET_TILES_H * 32
SCRIPT_LIMIT, OAM_LIMIT = 0x2A00, 0x57F0

MODE_NAMES = (
    "melee_attack", "melee_attack_back", "melee_crit", "melee_crit_back",
    "ranged_attack", "ranged_crit", "dodge", "ranged_dodge",
    "stand", "stand_alt", "ranged_stand", "miss",
)
LAYERED = ((0, 1), (2, 3))  # (front, back) modes shown at the same time
STANDING_MODES = (8, 9, 10)

CMD_WAIT_HP = 0x01
HIT_COMMANDS = (0x08, 0x09, 0x0A, 0x0B, 0x0C, 0x1A)
STRIKE_CLUSTER = (0x04, *HIT_COMMANDS, 0x1F)
CMD_NOTES = {
    0x01: "wait for HP depletion (hitstop)", 0x02: "dodge to back", 0x03: "start attack",
    0x04: "prepare HP depletion", 0x05: "cast spell", 0x06: "start opponent turn",
    0x07: "start attack 2", 0x08: "critical hit", 0x09: "critical hit", 0x0A: "critical hit",
    0x0B: "critical hit", 0x0C: "critical hit", 0x0D: "end of dodge", 0x0E: "start dodge",
    0x13: "ranged attack", 0x14: "heavy shake", 0x15: "light shake", 0x18: "dodge to front",
    0x1A: "normal hit", 0x1B: "attack sound", 0x1F: "hit",
}

_SHAPES = sorted(
    ((w, h, shape, size)
     for shape, sizes in enumerate((((1, 1), (2, 2), (4, 4), (8, 8)),
                                    ((2, 1), (4, 1), (4, 2), (8, 4)),
                                    ((1, 2), (1, 4), (2, 4), (4, 8))))
     for size, (w, h) in enumerate(sizes)),
    key=lambda s: (-s[0] * s[1], s[1]))
_DIMS = {(shape, size): (w, h) for w, h, shape, size in _SHAPES}


class BanimError(ValueError):
    pass


def _require(condition, message):
    if not condition:
        raise BanimError(message)


# ---------- LZ77 ----------

def lz77(data):
    """GBA BIOS LZ77 (type 0x10), VRAM-safe, with hash chains (the sheets are large)."""
    size = len(data)
    out = bytearray(struct.pack("<I", 0x10 | size << 8))
    chains = {}
    pos = 0

    def index(at):
        if at + 3 <= size:
            chains.setdefault(data[at:at + 3], []).append(at)

    data = bytes(data)
    while pos < size:
        flag_at = len(out)
        out.append(0)
        for bit in range(8):
            if pos >= size:
                break
            best, distance = 0, 0
            limit = min(18, size - pos)
            tries = 0
            for start in reversed(chains.get(data[pos:pos + 3], ())):
                if pos - start > 0x1000 or tries >= 64:
                    break
                if pos - start < 2:
                    continue
                tries += 1
                length = 3
                while length < limit and data[start + length] == data[pos + length]:
                    length += 1
                if length > best and length <= limit:
                    best, distance = length, pos - start
                    if length == limit:
                        break
            if best >= 3:
                out[flag_at] |= 0x80 >> bit
                out += struct.pack(">H", (best - 3) << 12 | (distance - 1))
                for at in range(pos, pos + best):
                    index(at)
                pos += best
            else:
                out.append(data[pos])
                index(pos)
                pos += 1
    out += bytes(-len(out) % 4)
    return bytes(out)


def unlz77(data, offset):
    _require(data[offset] == 0x10, f"no LZ77 data at {offset:#x}")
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
    return bytes(out[:size])


# ---------- Indexed PNG and JASC palette ----------

def encode_indexed_png(width, height, pixels, colours):
    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    rows = b"".join(b"\0" + bytes(pixels[y * width:(y + 1) * width]) for y in range(height))
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 3, 0, 0, 0))
            + chunk(b"PLTE", b"".join(bytes(c) for c in colours))
            + chunk(b"tRNS", b"\0")
            + chunk(b"IDAT", zlib.compress(rows, 6)) + chunk(b"IEND", b""))


def rgb(colour):
    return tuple((colour >> shift & 31) * 255 // 31 for shift in (0, 5, 10))


def bgr555(r, g, b):
    return (r >> 3) | (g >> 3) << 5 | (b >> 3) << 10


def write_pal(colours):
    lines = ["JASC-PAL", "0100", str(len(colours))] + ["%d %d %d" % rgb(c) for c in colours]
    return ("\r\n".join(lines) + "\r\n").encode("ascii")


def read_pal(text):
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    _require(len(lines) >= 3 and lines[0] == "JASC-PAL", "palette.pal is not a JASC-PAL file")
    try:
        colours = [bgr555(*(int(v) for v in line.split()[:3])) for line in lines[3:3 + int(lines[2])]]
    except (ValueError, TypeError):
        raise BanimError("palette.pal has an invalid colour line")
    _require(len(colours) >= 16, "palette.pal needs at least 16 colours")
    colours = colours[:64]
    while len(colours) < 64:  # missing factions reuse the player colours
        colours.append(colours[len(colours) % 16])
    return colours


def _indexed_pixels(png):
    """(width, height, indices, plte) of an 8/4-bit indexed PNG, or None for other PNGs."""
    if png[:8] != b"\x89PNG\r\n\x1a\n":
        raise BanimError("sheet.png is not a PNG file")
    pos, header, plte, idat = 8, None, b"", bytearray()
    while pos + 8 <= len(png):
        length = struct.unpack_from(">I", png, pos)[0]
        kind, body = png[pos + 4:pos + 8], png[pos + 8:pos + 8 + length]
        pos += 12 + length
        if kind == b"IHDR":
            header = struct.unpack(">IIBBBBB", body)
        elif kind == b"PLTE":
            plte = body
        elif kind == b"IDAT":
            idat += body
        elif kind == b"IEND":
            break
    _require(header is not None, "sheet.png has no header")
    width, height, depth, kind, _, _, interlace = header
    if kind != 3 or depth not in (4, 8):
        return None
    _require(not interlace, "sheet.png must not be interlaced")
    _require(0 < width <= 4096 and 0 < height <= 16384, "sheet.png has invalid dimensions")
    stride = width if depth == 8 else (width + 1) // 2
    raw = zlib.decompress(bytes(idat))
    _require(len(raw) >= (stride + 1) * height, "sheet.png is truncated")
    out, prev = bytearray(), bytearray(stride)
    for y in range(height):
        at = y * (stride + 1)
        filt, row = raw[at], bytearray(raw[at + 1:at + 1 + stride])
        if filt == 1:
            for i in range(1, stride):
                row[i] = (row[i] + row[i - 1]) & 0xFF
        elif filt == 2:
            row = bytearray((a + b) & 0xFF for a, b in zip(row, prev))
        elif filt in (3, 4):
            for i in range(stride):
                left = row[i - 1] if i else 0
                if filt == 3:
                    row[i] = (row[i] + (left + prev[i]) // 2) & 0xFF
                else:
                    row[i] = (row[i] + fe8_gfx._paeth(left, prev[i], prev[i - 1] if i else 0)) & 0xFF
        else:
            _require(filt == 0, f"sheet.png has unknown filter {filt}")
        prev = row
        if depth == 8:
            out += row
        else:
            out += bytes(v for byte in row for v in (byte >> 4, byte & 15))[:width]
    colours = [tuple(plte[i:i + 3]) for i in range(0, len(plte) - 2, 3)]
    return width, height, out, colours


def load_sheet(png, palette):
    """(width, height, 4-bit indices, player palette BGR555) of an edited sheet.

    Indexed PNGs with up to 16 colours keep their indices; anything else is mapped
    to the nearest colour of the player palette (transparent pixels become 0).
    """
    indexed = _indexed_pixels(png)
    if indexed is not None:
        width, height, pixels, plte = indexed
        if not pixels or max(pixels) < 16:
            colours = [bgr555(*c) for c in plte[:16]]
            return width, height, pixels, colours + palette[len(colours):16]
    try:
        width, height, rgba = fe8_gfx.decode_png(png, max_height=16384)
    except fe8_gfx.GfxError as error:
        raise BanimError(f"sheet.png: {error} (keep it indexed with 16 colours)")
    table = [rgb(c) for c in palette[:16]]
    cache = {}
    pixels = bytearray(width * height)
    for i in range(width * height):
        key = bytes(rgba[i * 4:i * 4 + 4])
        index = cache.get(key)
        if index is None:
            index = 0 if key[3] < 128 else min(
                range(1, 16), key=lambda n: sum((a - b) ** 2 for a, b in zip(table[n], key)))
            cache[key] = index
        pixels[i] = index
    return width, height, pixels, palette[:16]


# ---------- Vanilla animation decoding ----------

def vanilla_entry(data, anim_id):
    _require(1 <= anim_id <= VANILLA_COUNT, f"no vanilla battle animation {anim_id} (1..{VANILLA_COUNT})")
    at = TABLE + (anim_id - 1) * ENTRY
    name = bytes(data[at:at + 12]).split(b"\0")[0].decode("ascii", "replace")
    pointers = [struct.unpack_from("<I", data, at + 12 + 4 * i)[0] - GBA for i in range(5)]
    _require(all(0 < p < len(data) for p in pointers), f"battle animation {anim_id} has missing pointers")
    return name, pointers


def read_script(script, start):
    """Steps of one mode as [("frame", duration, tag, sheet, oam) | ("word", w)]."""
    steps, pos = [], start
    while pos + 4 <= len(script) and len(steps) < 1024:
        word = struct.unpack_from("<I", script, pos)[0]
        if word == 0x80000000:
            break
        if word >> 24 == 0x86:
            sheet, oam = struct.unpack_from("<II", script, pos + 4)
            steps.append(("frame", word & 0xFFFF, word >> 16 & 0xFF, sheet, oam))
            pos += 12
        else:
            steps.append(("word", word))
            pos += 4
    return steps


def _decode_tiles(sheet, tile):
    at = tile * 32
    chunk = sheet[at:at + 32]
    return bytes(v for byte in chunk for v in (byte & 15, byte >> 4))


def render_oam(sheet, oam, offset):
    """{(x, y): colour index} of one OAM frame, relative to the animation origin."""
    pixels, affine = {}, []
    header = struct.unpack_from("<I", oam, offset)[0]
    if header >> 16 == 0xFFFF:
        for _ in range(header & 0xFFFF):
            affine.append(struct.unpack_from("<4h", oam, offset + 4))
            offset += 12
    objs = []
    while offset + 12 <= len(oam) and len(objs) < 128:
        attr0, attr1, attr2, x, y = struct.unpack_from("<HHHhh", oam, offset)
        offset += 12
        if attr0 == 1 and attr1 == 0:
            break
        objs.append((attr0, attr1, attr2, x, y))
    for attr0, attr1, attr2, x, y in reversed(objs):  # the first object is on top
        dims = _DIMS.get((attr0 >> 14, attr1 >> 14))
        rotate = bool(attr0 & 0x100)
        if dims is None or (not rotate and attr0 & 0x200):
            continue
        width, height = dims[0] * 8, dims[1] * 8
        base = attr2 & 0x3FF
        tiles = {}

        def texel(u, v):
            key = base + (v // 8) * SHEET_TILES_W + u // 8
            tile = tiles.get(key)
            if tile is None:
                tile = tiles[key] = _decode_tiles(sheet, key)
            i = (v % 8) * 8 + u % 8
            return tile[i] if i < len(tile) else 0

        if rotate:
            group = attr1 >> 9 & 31
            pa, pb, pc, pd = affine[group] if group < len(affine) else (256, 0, 0, 256)
            box_w, box_h = (width * 2, height * 2) if attr0 & 0x200 else (width, height)
            for by in range(box_h):
                for bx in range(box_w):
                    dx, dy = bx - box_w // 2, by - box_h // 2
                    u = ((pa * dx + pb * dy) >> 8) + width // 2
                    v = ((pc * dx + pd * dy) >> 8) + height // 2
                    if 0 <= u < width and 0 <= v < height:
                        value = texel(u, v)
                        if value:
                            pixels[x + bx, y + by] = value
        else:
            for py in range(height):
                v = height - 1 - py if attr1 & 0x2000 else py
                for px in range(width):
                    value = texel(width - 1 - px if attr1 & 0x1000 else px, v)
                    if value:
                        pixels[x + px, y + py] = value
    return pixels


# ---------- Export ----------

def _word_step(word):
    if word & 0xFFFFFF00 == 0x85000000:
        step = {"cmd": f"0x{word & 0xFF:02X}"}
        if word & 0xFF in CMD_NOTES:
            step["note"] = CMD_NOTES[word & 0xFF]
        return step
    return {"raw": f"0x{word:08X}"}


def export_anim(rom_data, source_id, out_dir, anim_id=None):
    """Write per-mode PNGs, palette.pal and anim.json for vanilla animation source_id."""
    name, (modes_at, script_at, oam_at, _, pal_at) = vanilla_entry(rom_data, source_id)
    modes = struct.unpack_from("<12I", rom_data, modes_at)
    script = unlz77(rom_data, script_at)
    oam = unlz77(rom_data, oam_at)
    raw_pal = unlz77(rom_data, pal_at)
    palette = list(struct.unpack_from(f"<{len(raw_pal) // 2}H", raw_pal))[:64]
    while len(palette) < 64:
        palette.append(palette[len(palette) % 16])

    mode_cells, document = {}, {}
    sheets, rendered = {}, {}
    for mode, mode_name in enumerate(MODE_NAMES):
        steps, cells, cell_of = [], [], {}
        for step in read_script(script, modes[mode]):
            if step[0] == "frame":
                _, duration, tag, sheet, offset = step
                cell = cell_of.get((sheet, offset))
                if cell is None:
                    if sheet not in sheets:
                        sheets[sheet] = unlz77(rom_data, sheet - GBA)
                    cell = cell_of[sheet, offset] = len(cells)
                    if (sheet, offset) not in rendered:
                        rendered[sheet, offset] = render_oam(sheets[sheet], oam, offset)
                    cells.append(rendered[sheet, offset])
                entry = {"frame": cell, "duration": duration}
                if tag:
                    entry["tag"] = tag
                steps.append(entry)
            elif (step[1] == 0x85000000 | CMD_WAIT_HP and steps and "frame" in steps[-1]
                  and not steps[-1].get("strike")):
                steps[-1]["strike"] = True
            else:
                steps.append(_word_step(step[1]))
        document[mode_name] = steps
        mode_cells[mode_name] = cells

    xs = [x for cell in rendered.values() for x, _ in cell] or [0]
    ys = [y for cell in rendered.values() for _, y in cell] or [0]
    origin_x, origin_y = max(ORIGIN_X, -min(xs)), max(ORIGIN_Y, -min(ys))
    width = (max(FRAME_W, origin_x + max(xs) + 1) + 7) // 8 * 8
    height = (max(FRAME_H, origin_y + max(ys) + 1) + 7) // 8 * 8
    columns = max(1, min(8, 2048 // width))
    drawn = [name for name in MODE_NAMES if any(mode_cells[name])]

    info = {
        "format": 1,
        "animId": anim_id or source_id,
        "sourceAnimId": source_id,
        "name": name,
        "sheets": {name: f"{name}.png" for name in drawn},
        "palette": "palette.pal",
        "frameWidth": width,
        "frameHeight": height,
        "originX": origin_x,
        "originY": origin_y,
        "columns": columns,
        "exportedColours": palette[:16],
        "exportedLayers": {},
        "modes": document,
    }
    for front, back in LAYERED:
        a, b = (_parse_mode(MODE_NAMES[m], document[MODE_NAMES[m]], len(mode_cells[MODE_NAMES[m]]))
                for m in (front, back))
        info["exportedLayers"][MODE_NAMES[front]] = {
            "front": _timing_hash(a), "back": _timing_hash(b),
            "cells": [s[1] for s in a if s[0] == "frame"]}
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for stale in ("sheet.png", *(f"{name}.png" for name in MODE_NAMES)):
        (out_dir / stale).unlink(missing_ok=True)
    for name in drawn:
        cells = mode_cells[name]
        across = min(columns, len(cells))
        rows = (len(cells) + across - 1) // across
        canvas = bytearray(across * width * rows * height)
        for number, cell in enumerate(cells):
            left, top = number % across * width, number // across * height
            for (x, y), value in cell.items():
                canvas[(top + origin_y + y) * across * width + left + origin_x + x] = value
        (out_dir / f"{name}.png").write_bytes(encode_indexed_png(
            across * width, rows * height, canvas, [rgb(c) for c in palette[:16]]))
    (out_dir / "palette.pal").write_bytes(write_pal(palette))
    save_info(out_dir, info)
    return info


def save_info(directory, info):
    """anim.json with one script step per line, so it stays pleasant to edit."""
    head = {k: v for k, v in info.items() if k != "modes"}
    lines = ["{"] + [f"  {json.dumps(k)}: {json.dumps(v)}," for k, v in head.items()] + ['  "modes": {']
    names = list(info["modes"])
    for name in names:
        steps = ",\n".join("      " + json.dumps(s) for s in info["modes"][name])
        lines.append(f"    {json.dumps(name)}: [\n{steps}\n    ]{',' if name != names[-1] else ''}")
    lines += ["  }", "}"]
    (Path(directory) / "anim.json").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


# ---------- Loading an edited animation ----------

def _integer(value, what, low, high):
    _require(type(value) is int and low <= value <= high, f"{what} must be an integer in {low}..{high}")
    return value


def sheet_files(info):
    """{mode name: PNG file name} of a per-mode animation, or None for a single sheet.png."""
    sheets = info.get("sheets")
    if sheets is None:
        return None
    _require(isinstance(sheets, dict) and sheets, "anim.json: \"sheets\" must be a non-empty object")
    for name, file in sheets.items():
        _require(name in MODE_NAMES and file == f"{name}.png",
                 f"anim.json sheets: {name!r} must be a mode name mapped to \"<mode>.png\"")
    return sheets


def _load_cells(directory, file, palette, frame_w, frame_h):
    """(cells, player palette) of one spritesheet; a cell is a list of index rows."""
    try:
        width, height, pixels, player = load_sheet((directory / file).read_bytes(), palette)
    except OSError as error:
        raise BanimError(str(error))
    except BanimError as error:
        raise BanimError(str(error).replace("sheet.png", file))
    _require(width % frame_w == 0 and height % frame_h == 0,
             f"{file} is {width}x{height}, not a grid of {frame_w}x{frame_h} frames")
    columns, count = width // frame_w, (width // frame_w) * (height // frame_h)
    cells = []
    for number in range(count):
        left, top = number % columns * frame_w, number // columns * frame_h
        cells.append([bytes(pixels[(top + y) * width + left:(top + y) * width + left + frame_w])
                      for y in range(frame_h)])
    return cells, player


def load_anim(directory):
    """Read and validate anim.json, palette.pal and the spritesheets of one animation."""
    directory = Path(directory)
    try:
        info = json.loads((directory / "anim.json").read_text(encoding="utf-8"))
        _require(isinstance(info, dict) and info.get("format") == 1, "anim.json: unsupported \"format\"")
        palette = read_pal((directory / "palette.pal").read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError) as error:
        raise BanimError(str(error))
    frame_w = _integer(info.get("frameWidth"), "frameWidth", 8, 512)
    frame_h = _integer(info.get("frameHeight"), "frameHeight", 8, 512)
    origin_x = _integer(info.get("originX"), "originX", 0, frame_w)
    origin_y = _integer(info.get("originY"), "originY", 0, frame_h)

    files = sheet_files(info)
    loaded = {file: _load_cells(directory, file, palette, frame_w, frame_h)
              for file in (files.values() if files else ["sheet.png"])}
    exported = info.get("exportedColours")
    # A palette edited inside the image editor wins over the untouched palette.pal;
    # the most recently saved sheet wins when several were recoloured.
    edited = [((directory / file).stat().st_mtime_ns, player) for file, (_, player) in loaded.items()
              if not exported or [rgb(c) for c in player] != [rgb(c) for c in exported]]
    if edited:
        palette = max(edited, key=lambda e: e[0])[1] + palette[16:]

    source = info.get("modes")
    _require(isinstance(source, dict), "anim.json: \"modes\" must be an object")
    if files:
        # One cell list for the compiler; identical pictures share a cell. Modes
        # without a sheet show the blank cell 0.
        cells = [[bytes(frame_w)] * frame_h]
        numbers = {b"".join(cells[0]): 0}
        remap = []
        for name in MODE_NAMES:
            local = loaded[files[name]][0] if name in files else []
            table = []
            for cell in local:
                key = b"".join(cell)
                if key not in numbers:
                    numbers[key] = len(cells)
                    cells.append(cell)
                table.append(numbers[key])
            remap.append(table)
        modes = [_parse_mode(name, source.get(name), len(remap[i]) or 0x10000)
                 for i, name in enumerate(MODE_NAMES)]
    else:
        cells = loaded["sheet.png"][0]
        modes = [_parse_mode(name, source.get(name), len(cells)) for name in MODE_NAMES]
    _sync_layers(info.get("exportedLayers"), modes)
    for name, steps in zip(MODE_NAMES, modes):
        _check_mode(name, steps)
    for index in STANDING_MODES:  # the engine reads the standing frame directly
        _require(modes[index] and modes[index][0][0] == "frame",
                 f"anim.json {MODE_NAMES[index]} must start with a frame")
    if files:
        modes = [[("frame", table[s[1]] if table else 0, *s[2:]) if s[0] == "frame" else s for s in steps]
                 for table, steps in zip(remap, modes)]
    return {"info": info, "palette": palette, "cells": cells, "originX": origin_x,
            "originY": origin_y, "frameWidth": frame_w, "frameHeight": frame_h, "modes": modes}


def _parse_mode(name, raw, cell_count):
    """One anim.json mode as [("frame", cell, duration, tag, strike) | ("word", w)]."""
    _require(isinstance(raw, list), f"anim.json: missing mode {name!r}")
    steps = []
    for i, step in enumerate(raw):
        where = f"anim.json {name}[{i}]"
        _require(isinstance(step, dict), f"{where} must be an object")
        try:
            if "frame" in step:
                cell = _integer(step["frame"], f"{where} frame", 0, cell_count - 1)
                duration = _integer(step.get("duration"), f"{where} duration", 1, 0xFFFF)
                tag = _integer(step.get("tag", 0), f"{where} tag", 0, 255)
                steps.append(("frame", cell, duration, tag, bool(step.get("strike"))))
            elif "cmd" in step:
                steps.append(("word", 0x85000000 | _integer(int(str(step["cmd"]), 0), where, 0, 255)))
            else:
                word = _integer(int(str(step.get("raw")), 0), where, 0, 0xFFFFFFFF)
                _require(word != 0x80000000 and word >> 24 != 0x86, f"{where}: reserved raw word")
                steps.append(("word", word))
        except ValueError as error:
            raise BanimError(f"{where}: {error}")
    return steps


def _timing_hash(steps):
    """Fingerprint of everything in a mode except which pictures it shows."""
    timing = [(s[2], s[4]) if s[0] == "frame" else s[1] for s in steps]
    return zlib.crc32(json.dumps(timing).encode("ascii"))


def _sync_layers(exported, modes):
    """Keep each attack's back layer in step with its front layer (edits `modes`).

    An untouched pair is left alone (some vanilla pairs differ slightly and work).
    Once the front timing changes, the back layer takes durations, frame count,
    strike and commands from the front and keeps only its own pictures.
    """
    exported = exported if isinstance(exported, dict) else {}
    for front, back in LAYERED:
        name = MODE_NAMES[front]
        front_frames = [s for s in modes[front] if s[0] == "frame"]
        back_frames = [s for s in modes[back] if s[0] == "frame"]
        if not front_frames or not back_frames:
            continue
        original = exported.get(name)
        original = original if isinstance(original, dict) else {}
        if original.get("front") == _timing_hash(modes[front]):
            back_hash = _timing_hash(modes[back])
            if back_hash == original.get("back") or back_hash == original.get("front"):
                continue
            raise BanimError(f"anim.json {MODE_NAMES[back]}: its timing follows {name}; "
                             f"change durations, frames, strike and commands in {name} instead")
        # Which back picture goes with each front frame.
        ordinals = list(range(len(front_frames)))
        old_cells = original.get("cells")
        if len(back_frames) != len(front_frames) and isinstance(old_cells, list):
            matcher = difflib.SequenceMatcher(None, old_cells, [s[1] for s in front_frames], autojunk=False)
            for tag, i1, i2, j1, j2 in matcher.get_opcodes():
                for j in range(j1, j2):
                    ordinals[j] = max(0, i1 - 1) if tag == "insert" else min(i1 + j - j1, i2 - 1)
        pictures = iter(back_frames[min(i, len(back_frames) - 1)] for i in ordinals)
        synced = []
        for step in modes[front]:
            if step[0] == "frame":
                _, cell, _, tag, _ = next(pictures)
                step = ("frame", cell, step[2], tag, step[4])
            synced.append(step)
        modes[back] = synced


def _check_mode(name, steps):
    """C01 waits for HP depletion: before the hit command it would freeze the game."""
    hits = [i for i, s in enumerate(steps) if s[0] == "word" and s[1] >> 24 == 0x85 and s[1] & 0xFF in HIT_COMMANDS]
    strikes = [i for i, s in enumerate(steps)
               if (s[0] == "frame" and s[4]) or s == ("word", 0x85000000 | CMD_WAIT_HP)]
    if hits:
        _require(strikes and strikes[0] > hits[0],
                 f"anim.json {name}: the strike frame (C01) must come after the hit command")


def hit_frame(steps):
    """Frame ordinal that carries the first strike, or None."""
    ordinal = -1
    for step in steps:
        if "frame" in step:
            ordinal += 1
            if step.get("strike"):
                return ordinal
    return None


def set_strike(info, mode_name, ordinal):
    """Move the strike to frame `ordinal`, carrying the hit commands along."""
    _require(mode_name in MODE_NAMES and mode_name in info.get("modes", {}), f"unknown mode {mode_name!r}")
    steps = info["modes"][mode_name]
    old = hit_frame(steps)
    _require(old is not None, f"{mode_name} has no strike frame")
    frames = [s for s in steps if "frame" in s]
    _integer(ordinal, "strikeFrame", 0, len(frames) - 1)
    others, moving, seen = [], [], 0
    for step in steps:
        if "frame" in step:
            others.append(step)
            seen += 1
        elif "cmd" in step and int(step["cmd"], 0) in STRIKE_CLUSTER:
            moving.append((max(0, min(len(frames), seen + ordinal - old)), step))
        else:
            others.append(step)
    frames[old].pop("strike", None)
    frames[ordinal]["strike"] = True
    result, seen = [], 0
    for step in others + [None]:
        if step is None or "frame" in step:
            result += [s for at, s in moving if at == seen]
            seen += 1
        if step is not None:
            result.append(step)
    info["modes"][mode_name] = result


def set_frames(info, mode_name, frames):
    """Replace the (cell, duration) list of a mode, keeping its commands.

    Extra frames go after the last one; dropped frames come off the end. The layer
    behind the attacker gets the same durations and frame count.
    """
    _require(mode_name in MODE_NAMES, f"unknown mode {mode_name!r}")
    _require(isinstance(frames, list) and 1 <= len(frames) <= 255
             and all(isinstance(f, dict) for f in frames), "frames must be a list of 1..255 frames")
    for entry in frames:
        _integer(entry.get("frame"), "frame", 0, 0xFFFF)
        _integer(entry.get("duration"), "duration", 1, 0xFFFF)
    _resize_mode(info, mode_name, frames, True)
    back = f"{mode_name}_back"
    if back in info["modes"] and any("frame" in s for s in info["modes"][back]):
        _resize_mode(info, back, frames, False)


def _resize_mode(info, mode_name, frames, set_cells):
    steps = list(info["modes"][mode_name])
    at = [i for i, s in enumerate(steps) if "frame" in s]
    _require(at, f"{mode_name} has no frames to edit")
    for i, entry in zip(at, frames):
        steps[i] = {**steps[i], "duration": entry["duration"]}
        if set_cells:
            steps[i]["frame"] = entry["frame"]
    if len(frames) > len(at):
        last = steps[at[-1]]
        extra = [{"frame": e["frame"] if set_cells else last["frame"], "duration": e["duration"]}
                 for e in frames[len(at):]]
        steps[at[-1] + 1:at[-1] + 1] = extra
    else:
        dropped = at[len(frames):]
        lost_strike = any(steps[i].get("strike") for i in dropped)
        for i in reversed(dropped):
            del steps[i]
        if lost_strike:
            # The hit commands of the dropped strike must stay ahead of the new one.
            last = at[len(frames) - 1]
            tail = steps[last + 1:]
            hits = [s for s in tail if "cmd" in s and int(str(s["cmd"]), 0) in STRIKE_CLUSTER]
            steps[last:] = hits + [{**steps[last], "strike": True}] + [s for s in tail if s not in hits]
    info["modes"][mode_name] = steps


# ---------- Compile ----------

def slice_cell(cell, origin_x, origin_y):
    """Cut a cell into OBJs: [(x, y, w_tiles, h_tiles, shape, size, tile bytes)]."""
    height, width = len(cell), len(cell[0])
    rows = [y for y in range(height) if any(cell[y])]
    if not rows:
        return []
    top, bottom = rows[0], rows[-1] + 1
    left = min(len(cell[y]) - len(cell[y].lstrip(b"\0")) for y in rows)
    right = max(len(cell[y].rstrip(b"\0")) for y in rows)

    best = None
    for shift_x in (0, (-(right - left)) % 8, 4):
        for shift_y in (0, (-(bottom - top)) % 8, 4):
            x0, y0 = left - shift_x, top - shift_y
            tiles = {}
            for ty in range((bottom - y0 + 7) // 8):
                for tx in range((right - x0 + 7) // 8):
                    out = bytearray(32)
                    for py in range(8):
                        y = y0 + ty * 8 + py
                        if not 0 <= y < height:
                            continue
                        for px in range(8):
                            x = x0 + tx * 8 + px
                            if 0 <= x < width and cell[y][x]:
                                out[py * 4 + px // 2] |= cell[y][x] << (4 * (px & 1))
                    if any(out):
                        tiles[tx, ty] = bytes(out)
            if best is None or len(tiles) < len(best[2]):
                best = (x0, y0, tiles)
    x0, y0, tiles = best

    todo, covered, objs = set(tiles), set(), []
    while todo:
        tx, ty = min(todo, key=lambda t: (t[1], t[0]))
        choice = None
        for w, h, shape, size in _SHAPES:  # largest first; (tx, ty) lies in the top row
            for ax in range(tx, tx - w, -1):
                area = [(ax + i, ty + j) for j in range(h) for i in range(w)]
                used = sum(t in todo for t in area)
                if used * 4 >= w * h * 3 and not covered.intersection(area):
                    choice = (ax, w, h, shape, size, area)
                    break
            if choice:
                break
        ax, w, h, shape, size, area = choice
        covered.update(area)
        todo.difference_update(area)
        data = b"".join(tiles.get(t, bytes(32)) for t in area)
        objs.append((x0 + ax * 8 - origin_x, y0 + ty * 8 - origin_y, w, h, shape, size, data))
    return objs


class _Sheet:
    def __init__(self):
        self.data = bytearray(SHEET_BYTES)
        self.used = [0] * SHEET_TILES_H  # bit per tile column
        self.blocks = {}
        self.cells = {}

    def copy(self):
        other = _Sheet()
        other.data, other.used = bytearray(self.data), list(self.used)
        other.blocks, other.cells = dict(self.blocks), dict(self.cells)
        return other

    def place(self, w, h, data):
        key = (w, h, data)
        if key in self.blocks:
            return self.blocks[key]
        mask = (1 << w) - 1
        for y in range(SHEET_TILES_H - h + 1):
            for x in range(SHEET_TILES_W - w + 1):
                if all(not self.used[y + j] & mask << x for j in range(h)):
                    for j in range(h):
                        self.used[y + j] |= mask << x
                        at = ((y + j) * SHEET_TILES_W + x) * 32
                        self.data[at:at + w * 32] = data[j * w * 32:(j + 1) * w * 32]
                    self.blocks[key] = y * SHEET_TILES_W + x
                    return self.blocks[key]
        return None

    def add(self, cell, objs):
        """Place every OBJ of a cell (all or nothing is up to the caller's copy)."""
        if cell in self.cells:
            return True
        placed = []
        for x, y, w, h, shape, size, data in sorted(objs, key=lambda o: -o[2] * o[3]):
            tile = self.place(w, h, data)
            if tile is None:
                return False
            placed.append((x, y, w, shape, size, tile))
        self.cells[cell] = placed
        return True


def _oam_block(placed, mirrored):
    out = bytearray()
    for x, y, w, shape, size, tile in placed:
        attr1 = size << 14
        if mirrored:
            x, attr1 = -x - w * 8, attr1 | 0x1000
        out += struct.pack("<HHHhhH", shape << 14, attr1, tile, x, y, 0)
    return out + struct.pack("<HHHhhH", 1, 0, 0, 0, 0, 0)


def compile_anim(anim):
    """Turn a loaded animation into sheets, OAM, per-mode script words and palette.

    Returns {"sheets": [bytes], "oam_r", "oam_l", "modes": [offsets],
    "script": bytearray, "relocations": [(script offset, sheet index)], "palette"}.
    """
    cells = anim["cells"]
    sliced = {}

    def objs(cell):
        if cell not in sliced:
            sliced[cell] = slice_cell(cells[cell], anim["originX"], anim["originY"])
        return sliced[cell]

    modes = anim["modes"]
    frames = [[s for s in steps if s[0] == "frame"] for steps in modes]
    partner = {}  # (mode, frame ordinal) -> (mode, ordinal) shown with it
    for front, back in LAYERED:
        for i in range(min(len(frames[front]), len(frames[back]))):
            partner[front, i], partner[back, i] = (back, i), (front, i)

    sheets = [_Sheet()]
    choice = {}  # (mode, ordinal) -> sheet index
    for mode in range(12):
        for i, step in enumerate(frames[mode]):
            if (mode, i) in choice:
                continue
            keys = [(mode, i)] + ([partner[mode, i]] if (mode, i) in partner else [])
            wanted = [frames[m][n][1] for m, n in keys]
            index = next((n for n, s in enumerate(sheets) if all(c in s.cells for c in wanted)), None)
            if index is None:
                for sheet in (sheets[-1], _Sheet()):
                    trial = sheet.copy()
                    if all(trial.add(c, objs(c)) for c in wanted):
                        if sheet is sheets[-1]:
                            sheets[-1] = trial
                        else:
                            sheets.append(trial)
                        index = len(sheets) - 1
                        break
                _require(index is not None,
                         f"frame(s) {sorted(set(wanted))} need more than one 256x64 sheet of tiles; "
                         "draw less in them")
            for key in keys:
                choice[key] = index

    oam_r, oam_l, offsets = bytearray(), bytearray(), {}
    for (mode, i), index in sorted(choice.items()):
        cell = frames[mode][i][1]
        if (cell, index) not in offsets:
            offsets[cell, index] = len(oam_r)
            placed = sheets[index].cells[cell]
            oam_r += _oam_block(placed, False)
            oam_l += _oam_block(placed, True)
    _require(len(oam_r) <= OAM_LIMIT,
             f"OAM data is {len(oam_r)} bytes (limit {OAM_LIMIT}); use fewer or simpler frames")

    script, starts, relocations = bytearray(), [], []
    for mode, steps in enumerate(modes):
        starts.append(len(script))
        ordinal = 0
        for step in steps:
            if step[0] == "word":
                script += struct.pack("<I", step[1])
                continue
            _, cell, duration, tag, strike = step
            index = choice[mode, ordinal]
            relocations.append((len(script) + 4, index))
            script += struct.pack("<III", 0x86000000 | tag << 16 | duration, 0, offsets[cell, index])
            if strike:
                script += struct.pack("<I", 0x85000000 | CMD_WAIT_HP)
            ordinal += 1
        script += struct.pack("<I", 0x80000000)
    _require(len(script) <= SCRIPT_LIMIT,
             f"battle script is {len(script)} bytes (limit {SCRIPT_LIMIT}); use fewer frames")
    return {"sheets": [bytes(s.data) for s in sheets], "oam_r": bytes(oam_r), "oam_l": bytes(oam_l),
            "modes": starts, "script": script, "relocations": relocations,
            "palette": struct.pack("<64H", *anim["palette"])}


# ---------- ROM and project integration ----------

def anim_dirs(project):
    """{anim id: directory} of projects/<slug>/battle_anims/<id>/."""
    root = Path(project) / "battle_anims"
    found = {}
    if root.is_dir():
        for child in root.iterdir():
            if child.name.isdigit() and (child / "anim.json").is_file():
                found[int(child.name)] = child
    return dict(sorted(found.items()))


_BANIM_BUILD_CACHE = {}


def _compile_anim_cached(directory):
    """Content-addressed cache around load_anim + compile_anim + LZ77 packing."""
    directory = Path(directory)
    h = hashlib.sha256()
    h.update(f"v2|{Path(__file__).stat().st_mtime_ns}".encode("utf-8"))
    for path in sorted(directory.iterdir()):
        if path.is_file() and path.suffix.lower() in (".json", ".pal", ".png"):
            h.update(path.name.encode("utf-8") + b"\0" + path.read_bytes() + b"\0")
    key = h.hexdigest()[:24]
    cached = _BANIM_BUILD_CACHE.get(key)
    if cached is not None:
        return cached
    cache_dir = Path(tempfile.gettempdir()) / "fe_hack_studio_cache"
    cache_file = cache_dir / f"banim_{key}.json"
    if cache_file.is_file():
        try:
            doc = json.loads(cache_file.read_text(encoding="utf-8"))
            out = {
                "info_name": doc["info_name"],
                "frames": int(doc["frames"]),
                "modes": doc["modes"],
                "script": base64.b64decode(doc["script"]),
                "relocations": [tuple(p) for p in doc["relocations"]],
                "oam_r_lz": base64.b64decode(doc["oam_r_lz"]),
                "oam_l_lz": base64.b64decode(doc["oam_l_lz"]),
                "oam_r_len": int(doc["oam_r_len"]),
                "palette_lz": base64.b64decode(doc["palette_lz"]),
                "sheets_lz": [base64.b64decode(s) for s in doc["sheets_lz"]],
            }
            _BANIM_BUILD_CACHE[key] = out
            return out
        except (OSError, ValueError, KeyError):
            pass
    anim = load_anim(directory)
    compiled = compile_anim(anim)
    out = {
        "info_name": str(anim["info"].get("name") or ""),
        "frames": len(anim["cells"]),
        "modes": compiled["modes"],
        "script": bytes(compiled["script"]),
        "relocations": compiled["relocations"],
        "oam_r_lz": lz77(compiled["oam_r"]),
        "oam_l_lz": lz77(compiled["oam_l"]),
        "oam_r_len": len(compiled["oam_r"]),
        "palette_lz": lz77(compiled["palette"]),
        "sheets_lz": [lz77(s) for s in compiled["sheets"]],
    }
    _BANIM_BUILD_CACHE[key] = out
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(
            json.dumps({
                "info_name": out["info_name"],
                "frames": out["frames"],
                "modes": out["modes"],
                "script": base64.b64encode(out["script"]).decode("ascii"),
                "relocations": [list(p) for p in out["relocations"]],
                "oam_r_lz": base64.b64encode(out["oam_r_lz"]).decode("ascii"),
                "oam_l_lz": base64.b64encode(out["oam_l_lz"]).decode("ascii"),
                "oam_r_len": out["oam_r_len"],
                "palette_lz": base64.b64encode(out["palette_lz"]).decode("ascii"),
                "sheets_lz": [base64.b64encode(s).decode("ascii") for s in out["sheets_lz"]],
            }),
            encoding="utf-8",
        )
    except OSError:
        pass
    return out


def build(rom, project):
    """Write every project battle animation into `rom` (build_rom.Rom)."""
    dirs = anim_dirs(project)
    if not dirs:
        return []
    for anim_id in dirs:
        _require(1 <= anim_id <= MAX_ID, f"battle_anims/{anim_id}: id must be 1..{MAX_ID}")

    table = TABLE
    last = max(dirs)
    if last > VANILLA_COUNT:
        missing = [i for i in range(VANILLA_COUNT + 1, last) if i not in dirs]
        entries = bytearray((last + 1) * ENTRY)  # keeps a zero terminator
        entries[:VANILLA_COUNT * ENTRY] = rom.data[TABLE:TABLE + VANILLA_COUNT * ENTRY]
        for i in missing:  # unused ids alias animation 1 so they never crash
            entries[(i - 1) * ENTRY:i * ENTRY] = entries[:ENTRY]
        address = rom.alloc(bytes(entries))
        table = address - GBA
        needle = struct.pack("<I", GBA + TABLE)
        sites = [at for at in range(0, TABLE_SITES_SCAN, 4) if rom.data[at:at + 4] == needle]
        _require(sites, "could not locate ROM references to gBattleAnimTable")
        for n, at in enumerate(sites):
            struct.pack_into("<I", rom.data, at, address)
            rom.repointed.append({"table": "gBattleAnimTable", "index": n, "entry": GBA + at,
                                  "old": GBA + TABLE, "new": address})

    built = []
    for anim_id, directory in dirs.items():
        try:
            out = _compile_anim_cached(directory)
        except BanimError as error:
            raise BanimError(f"battle_anims/{anim_id}: {error}")
        sheets = [rom.alloc(s) for s in out["sheets_lz"]]
        script = bytearray(out["script"])
        for at, index in out["relocations"]:
            struct.pack_into("<I", script, at, sheets[index])
        pointers = [
            rom.alloc(struct.pack("<24I", *out["modes"], *([0] * 12))),
            rom.alloc(lz77(script)),
            rom.alloc(out["oam_r_lz"]),
            rom.alloc(out["oam_l_lz"]),
            rom.alloc(out["palette_lz"]),
        ]
        name = (out["info_name"] or f"custom_{anim_id}").encode("ascii", "replace")[:11]
        entry = table + (anim_id - 1) * ENTRY
        rom.data[entry:entry + ENTRY] = struct.pack("<12s5I", name, *pointers)
        rom.repointed.append({"table": "gBattleAnimTable", "index": anim_id - 1, "entry": GBA + entry,
                              "old": 0, "new": pointers[1]})
        built.append({"id": anim_id, "entry": GBA + entry, "sheets": sheets,
                      "frames": out["frames"], "oamBytes": out["oam_r_len"],
                      "scriptBytes": len(script)})
    return built


# ---------- Studio preview ----------

@lru_cache(maxsize=8)
def _cached_anim(directory, stamp):
    return load_anim(directory)


def cached_anim(directory):
    directory = Path(directory)
    stamp = tuple(sorted((p.name, p.stat().st_mtime_ns, p.stat().st_size)
                         for p in directory.iterdir() if p.suffix in (".png", ".pal", ".json")))
    return _cached_anim(str(directory), stamp)


def preview(directory, faction="player", mode=0, width=160, height=112, ox=96, oy=84):
    """Frames of one mode as PNGs, in the shape of rom_assets.battle_anim_frames."""
    anim = cached_anim(directory)
    _require(faction in FACTIONS and 0 <= mode < 12, "unknown faction or mode")
    bank = FACTIONS.index(faction) * 16
    colours = [bytes((*rgb(c), 255)) for c in anim["palette"][bank:bank + 16]]
    candidates = (mode, 4, 8) if mode == 0 else (mode, 5, 0, 8) if mode == 2 else (mode, 8, 0)
    for chosen in candidates:
        steps = [s for s in anim["modes"][chosen] if s[0] == "frame"]
        if len(steps) > 1 or chosen == 8:
            break
    _require(steps, f"no frames for mode {mode}")
    # melee_attack/melee_crit run side by side with a layer drawn behind them.
    back_mode = dict(LAYERED).get(chosen)
    behind = [s[1] for s in anim["modes"][back_mode] if s[0] == "frame"] if back_mode is not None else []
    images, image_of, frames, strike = [], {}, [], None
    for ordinal, (_, cell, duration, _, is_strike) in enumerate(steps):
        under = behind[min(ordinal, len(behind) - 1)] if behind else None
        if (cell, under) not in image_of:
            rgba = bytearray(width * height * 4)
            for layer in (under, cell):
                if layer is None:
                    continue
                rows = anim["cells"][layer]
                for y in range(height):
                    sy = anim["originY"] - oy + y
                    if not 0 <= sy < len(rows):
                        continue
                    for x in range(width):
                        sx = anim["originX"] - ox + x
                        if 0 <= sx < len(rows[sy]) and rows[sy][sx]:
                            rgba[(y * width + x) * 4:(y * width + x + 1) * 4] = colours[rows[sy][sx]]
            image_of[cell, under] = len(images)
            images.append(fe8_gfx.encode_png(width, height, rgba))
        if is_strike and strike is None:
            strike = ordinal
        frames.append({"duration": duration, "image": image_of[cell, under]})
    return {"width": width, "height": height, "images": images, "frames": frames, "hitFrame": strike}
