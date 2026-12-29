"""FE8 animated map tiles (`objAnimId`) <-> Aseprite-friendly tile sheets.

The chapter record's `map.objAnimId` indexes gChapterDataAssetTable, which points
at a `struct MapObjAnimFrm[]` { u16 duration, u16 size, const u8 *gfx } ended by
a zero duration. Every VBlank BMapVSync_UpdateMapImgAnimations copies the current
frame to BG_TILE_ADDR(0x140) = VRAM 0x0600A000, which is tile 0x100 of the map's
tileset graphics (loaded at 0x06008000). A frame stays for `duration + 1` frames.

An animation lives in `projects/<slug>/tile_anims/<id>/`:
  sheet.png       indexed 16-colour PNG, 32 tiles (256px) wide; the frames are
                  stacked top to bottom, each `tilesPerFrame` tiles
  tileanim.json   name, source, tileset, target, tilesPerFrame, paletteBank,
                  colors (the bank in BGR555) and frames [{"duration": ticks}]

`duration` is the number of 60fps ticks the frame is on screen. The number of
frames is the number of rows of frames in sheet.png; extra frames painted without
a duration reuse the last one.

`target` says where the animation is used (null: a draft that is only validated):
  {"objAnimId": n}  replaces that vanilla animation everywhere
  {"tileset": n}    every chapter using that tileset gets this animation
  {"chapter": n}    one ROM chapter slot
Shared by server/ (export, preview) and tools/build_rom.py. Pure standard library.
"""
import json
import re
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fe8_banim  # noqa: E402

GBA = 0x08000000
ASSET_TABLE, ASSET_COUNT, MAX_ASSET_ID = 0x8B363C, 236, 255
CHAPTER_TABLE, CHAPTER_SIZE, CHAPTER_COUNT = 0x8B0890, 0x94, 79
OBJ_ANIM_FIELD = 9  # ROMChapterData.map.objAnimId
FIRST_TILE = 0x100  # of the map tileset graphics
MAX_TILES = 128
ROW_TILES = 32
SHEET_WIDTH = ROW_TILES * 8
MAX_FRAMES = 64
MIN_TICKS, MAX_TICKS = 2, 600
ID_PATTERN = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")
TARGET_KINDS = ("objAnimId", "tileset", "chapter")


class TileAnimError(ValueError):
    pass


def _require(condition, message):
    if not condition:
        raise TileAnimError(message)


def _u16(data, at):
    return struct.unpack_from("<H", data, at)[0]


def _u32(data, at):
    return struct.unpack_from("<I", data, at)[0]


def _asset(data, index):
    """File offset of a gChapterDataAssetTable entry, or None."""
    value = _u32(data, ASSET_TABLE + 4 * index)
    return value - GBA if GBA <= value < GBA + len(data) else None


def _graphics(data, offset):
    if data[offset] == 0x10:
        return fe8_banim.unlz77(data, offset)
    _require(data[offset] == 0, f"unsupported compression at {offset:#x}")
    return bytes(data[offset + 4:offset + (_u32(data, offset) >> 8)])


# ---------- Vanilla data ----------

def tilesets(data):
    """Unique (obj1, obj2, palette, config) tilesets of the chapter table, numbered like Studio's."""
    found = {}
    for chapter in range(CHAPTER_COUNT):
        record = CHAPTER_TABLE + chapter * CHAPTER_SIZE
        ids = tuple(data[record + 4:record + 8])
        if any(_asset(data, i) is None for i in (ids[0], ids[2], ids[3])):
            continue
        found.setdefault(ids, []).append(chapter)
    return [{"id": n, "obj1": ids[0], "obj2": ids[1], "palette": ids[2], "config": ids[3],
             "chapters": chapters} for n, (ids, chapters) in enumerate(found.items(), start=1)]


def tileset(data, tileset_id):
    entry = next((t for t in tilesets(data) if t["id"] == tileset_id), None)
    _require(entry is not None, f"no tileset {tileset_id!r}")
    return entry


def chapter_anim_id(data, chapter):
    return data[CHAPTER_TABLE + chapter * CHAPTER_SIZE + OBJ_ANIM_FIELD]


def tileset_anim_ids(data, tileset_id):
    """{objAnimId: [chapter slots]} of one tileset, most used first."""
    found = {}
    for chapter in tileset(data, tileset_id)["chapters"]:
        anim = chapter_anim_id(data, chapter)
        if anim and _asset(data, anim) is not None:
            found.setdefault(anim, []).append(chapter)
    return dict(sorted(found.items(), key=lambda item: -len(item[1])))


def vanilla_anim_ids(data):
    found = {chapter_anim_id(data, c) for c in range(CHAPTER_COUNT)}
    return sorted(i for i in found if i and _asset(data, i) is not None)


def vanilla_frames(data, anim_id):
    """[(ticks, 4bpp tile bytes)] of a vanilla objAnimId.

    Vanilla animations 28 and 125 declare size 0x800 (64 tiles) while spacing
    their frame pointers 0x400 bytes (32 tiles) apart; only the first 32 tiles
    belong to each frame (the second half overlaps the next frame, and on the
    last frame reads past the strip into unrelated ROM data). Trim to the
    uniform pointer stride when it is a valid multiple of a tile row.
    """
    _require(anim_id in vanilla_anim_ids(data), f"no vanilla tile animation {anim_id!r}")
    at, raw = _asset(data, anim_id), []
    while _u16(data, at):
        _require(len(raw) < MAX_FRAMES, f"tile animation {anim_id} is not terminated")
        duration, size, pointer = struct.unpack_from("<HHI", data, at)
        raw.append((duration + 1, size, pointer - GBA))
        at += 8
    strides = {b[2] - a[2] for a, b in zip(raw, raw[1:])}
    stride = next(iter(strides)) if len(strides) == 1 else 0
    row_bytes = ROW_TILES * 32
    if stride > 0 and stride % row_bytes == 0:
        raw = [(ticks, min(size, stride), off) for ticks, size, off in raw]
    return [(ticks, bytes(data[off:off + size])) for ticks, size, off in raw]


def tileset_gfx(data, entry):
    """The 4bpp graphics of a tileset as the map loads them (obj2 at tile 0x200)."""
    gfx = bytearray(_graphics(data, _asset(data, entry["obj1"])))
    if entry["obj2"] and _asset(data, entry["obj2"]) is not None:
        gfx = gfx.ljust(0x4000, b"\0")[:0x4000] + _graphics(data, _asset(data, entry["obj2"]))
    return bytes(gfx)


def tileset_palette(data, entry):
    """160 BGR555 colours (10 banks)."""
    offset = _asset(data, entry["palette"])
    return [_u16(data, offset + 2 * i) for i in range(160)]


def default_bank(data, entry, tiles):
    """The palette bank most metatile corners use for the animated tiles."""
    config = _graphics(data, _asset(data, entry["config"]))
    counts = [0] * 10
    for at in range(0, 0x2000, 2):
        cell = _u16(config, at)
        if FIRST_TILE <= cell & 0x3FF < FIRST_TILE + tiles:
            counts[(cell >> 12) % 10] += 1
    return counts.index(max(counts))


# ---------- Tiles <-> pixels ----------

def tiles_to_pixels(blob):
    """4bpp tiles -> indices of a 256px wide image, ROW_TILES tiles per row."""
    tiles = len(blob) // 32
    height = (tiles + ROW_TILES - 1) // ROW_TILES * 8
    pixels = bytearray(SHEET_WIDTH * height)
    for tile in range(tiles):
        x, y = tile % ROW_TILES * 8, tile // ROW_TILES * 8
        for row in range(8):
            at = (y + row) * SHEET_WIDTH + x
            line = blob[tile * 32 + row * 4:tile * 32 + row * 4 + 4]
            pixels[at:at + 8] = bytes(v for byte in line for v in (byte & 15, byte >> 4))
    return pixels


def pixels_to_tiles(pixels, tiles):
    blob = bytearray(tiles * 32)
    for tile in range(tiles):
        x, y = tile % ROW_TILES * 8, tile // ROW_TILES * 8
        for row in range(8):
            at = (y + row) * SHEET_WIDTH + x
            for col in range(0, 8, 2):
                blob[tile * 32 + row * 4 + col // 2] = pixels[at + col] | pixels[at + col + 1] << 4
    return bytes(blob)


def frame_height(tiles):
    return tiles // ROW_TILES * 8


# ---------- Project files ----------

def anim_dirs(project):
    """{animation id: directory} of projects/<slug>/tile_anims/<id>/."""
    root = Path(project) / "tile_anims"
    if not root.is_dir():
        return {}
    return {child.name: child for child in sorted(root.iterdir())
            if ID_PATTERN.fullmatch(child.name) and (child / "tileanim.json").is_file()}


def save_info(directory, info):
    (Path(directory) / "tileanim.json").write_text(json.dumps(info, indent=2) + "\n",
                                                   encoding="utf-8", newline="\n")


def write_sheet(directory, frames, colors):
    """Write sheet.png from [4bpp frame bytes]."""
    pixels = b"".join(bytes(tiles_to_pixels(f)) for f in frames)
    (Path(directory) / "sheet.png").write_bytes(fe8_banim.encode_indexed_png(
        SHEET_WIDTH, len(pixels) // SHEET_WIDTH, pixels, [fe8_banim.rgb(c) for c in colors]))


def create(directory, frames, *, name, source, tileset_id, palette160, bank, target=None):
    """Write sheet.png and tileanim.json from [(ticks, 4bpp bytes)]."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    colors = list(palette160[bank * 16:bank * 16 + 16])
    info = {
        "format": 1, "name": name, "source": source, "tileset": tileset_id, "target": target,
        "tilesPerFrame": len(frames[0][1]) // 32, "paletteBank": bank, "colors": colors,
        "frames": [{"duration": ticks} for ticks, _ in frames],
    }
    write_sheet(directory, [gfx for _, gfx in frames], colors)
    save_info(directory, info)
    return info


def check_target(target):
    if target is None:
        return
    _require(isinstance(target, dict) and len(target) == 1 and next(iter(target)) in TARGET_KINDS
             and type(next(iter(target.values()))) is int,
             "target must be null or one of {\"objAnimId\"|\"tileset\"|\"chapter\": n}")


def load_info(directory):
    try:
        info = json.loads((Path(directory) / "tileanim.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise TileAnimError(f"tileanim.json: {error}")
    _require(isinstance(info, dict) and info.get("format") == 1, "tileanim.json: unsupported \"format\"")
    check_target(info.get("target"))
    tiles = info.get("tilesPerFrame")
    _require(type(tiles) is int and 0 < tiles <= MAX_TILES and tiles % ROW_TILES == 0,
             f"tilesPerFrame must be a multiple of {ROW_TILES} up to {MAX_TILES}")
    bank = info.get("paletteBank")
    _require(type(bank) is int and 0 <= bank < 10, "paletteBank must be 0..9")
    colors = info.get("colors")
    _require(isinstance(colors, list) and len(colors) == 16
             and all(type(c) is int and 0 <= c <= 0x7FFF for c in colors),
             "colors must be 16 BGR555 integers")
    frames = info.get("frames")
    _require(isinstance(frames, list) and 1 <= len(frames) <= MAX_FRAMES,
             f"frames must hold 1..{MAX_FRAMES} entries")
    for frame in frames:
        ticks = frame.get("duration") if isinstance(frame, dict) else None
        _require(type(ticks) is int and MIN_TICKS <= ticks <= MAX_TICKS,
                 f"frame duration must be {MIN_TICKS}..{MAX_TICKS} ticks")
    return info


def load(directory):
    """(tileanim.json, [(ticks, 4bpp bytes)]) of an edited animation."""
    directory = Path(directory)
    info = load_info(directory)
    try:
        width, height, pixels, _ = fe8_banim.load_sheet(
            (directory / "sheet.png").read_bytes(), info["colors"])
    except (OSError, fe8_banim.BanimError) as error:
        raise TileAnimError(str(error))
    tiles = info["tilesPerFrame"]
    rows = frame_height(tiles)
    count = height // rows
    _require(width == SHEET_WIDTH and height % rows == 0 and 1 <= count <= MAX_FRAMES,
             f"sheet.png is {width}x{height}; it must be {SHEET_WIDTH} wide and hold 1..{MAX_FRAMES} "
             f"frames of {rows} rows")
    durations = [f["duration"] for f in info["frames"]]
    size = SHEET_WIDTH * rows
    return info, [(durations[min(n, len(durations) - 1)],
                   pixels_to_tiles(pixels[n * size:(n + 1) * size], tiles)) for n in range(count)]


def compile_table(rom, frames):
    """Place the tile strips and MapObjAnimFrm[] in free space; returns the table address."""
    placed, table = {}, bytearray()
    for ticks, gfx in frames:
        if gfx not in placed:
            placed[gfx] = rom.alloc(gfx)
        table += struct.pack("<HHI", ticks - 1, len(gfx), placed[gfx])
    return rom.alloc(bytes(table) + bytes(8))


# ---------- ROM packing ----------

def build(rom, project):
    """Compile every project animation into `rom` (build_rom.Rom).

    Returns (manifest, pending): `pending` are the chapter assignments, which need
    new asset ids; pass them to finalize() once nothing else edits the asset table.
    """
    manifest, pending, claimed, slots = [], [], {}, {}
    for anim_id, directory in anim_dirs(project).items():
        try:
            info, frames = load(directory)
            target = info.get("target")
            entry = {"id": anim_id, "target": target, "frames": len(frames),
                     "tiles": info["tilesPerFrame"], "durations": [t for t, _ in frames]}
            if target is not None:
                (kind, value), = target.items()
                _require((kind, value) not in claimed,
                         f"{kind} {value} is already used by animation {claimed.get((kind, value))!r}")
                claimed[kind, value] = anim_id
                chapters = []
                if kind == "objAnimId":
                    _require(value in vanilla_anim_ids(rom.base), f"no vanilla tile animation {value}")
                elif kind == "tileset":
                    chapters = tileset(rom.base, value)["chapters"]
                else:
                    _require(0 <= value < CHAPTER_COUNT, f"no ROM chapter {value}")
                    chapters = [value]
                entry["table"] = address = compile_table(rom, frames)
                if kind == "objAnimId":
                    rom.repoint("gChapterDataAssetTable", ASSET_TABLE, value, address)
                    entry["assetId"] = value
                else:
                    pending.append((entry, address))
                    # A single chapter beats its tileset.
                    for chapter in chapters:
                        if kind == "chapter" or chapter not in slots:
                            slots[chapter] = entry
                    entry["chapters"] = chapters
        except TileAnimError as error:
            raise TileAnimError(f"tile_anims/{anim_id}: {error}")
        manifest.append(entry)
    return manifest, (pending, slots)


def finalize(rom, pending, repoint_table, extra=()):
    """Append new assets to a relocated asset table and patch the animated chapters.

    `extra` are addresses that already own the ids from ASSET_COUNT on (custom tilesets);
    the assigned animations follow them.
    """
    entries, slots = pending
    if not entries and not extra:
        return
    first = ASSET_COUNT + len(extra)
    _require(first + len(entries) <= MAX_ASSET_ID + 1,
             f"only {MAX_ASSET_ID + 1 - ASSET_COUNT} custom tileset assets and "
             "tileset/chapter tile animations fit")
    table = bytearray(rom.data[ASSET_TABLE:ASSET_TABLE + 4 * ASSET_COUNT])
    table += b"".join(struct.pack("<I", address) for address in extra)
    for number, (entry, address) in enumerate(entries):
        entry["assetId"] = first + number
        table += struct.pack("<I", address)
    new_table = rom.alloc(bytes(table))
    repoint_table(rom, ASSET_TABLE, new_table, "gChapterDataAssetTable")
    rom.asset_table = new_table - GBA  # later table writes must go to the live copy
    for chapter, entry in sorted(slots.items()):
        rom.data[CHAPTER_TABLE + chapter * CHAPTER_SIZE + OBJ_ANIM_FIELD] = entry["assetId"]
