"""On-demand FE8 US base-ROM asset extractor.

Everything is decoded from the user's own ROM at request time and cached in
memory only; no ROM data is ever written into the repository. Table addresses
are the FE8 US symbols (super-sacred-stones port/data/rom_symbols_us.txt).
"""
import hashlib
import os
import struct
import sys
import threading
import zlib
from functools import lru_cache
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import build_rom  # noqa: E402

# File offsets.
CHAPTER_TABLE = build_rom.CHAPTER_TABLE
CHAPTER_SIZE = build_rom.CHAPTER_SIZE
CHAPTER_COUNT = build_rom.CHAPTER_COUNT
ASSET_TABLE = build_rom.ASSET_TABLE
CHARACTER_TABLE, CHARACTER_SIZE = 0x803D64, 0x34
CLASS_TABLE, CLASS_SIZE = 0x807164, 0x54
ITEM_TABLE, ITEM_SIZE = 0x809B10, 0x24
ITEM_ICONS, ITEM_ICON_PALETTES = 0x5926F4, 0x5996F4
PORTRAIT_TABLE, PORTRAIT_SIZE = 0x8ACBE0, 0x1C
MAP_SPRITE_TABLE = 0x8AF880
MAP_SPRITE_PALETTES = {"player": 0x59EE20, "enemy": 0x59EE40, "npc": 0x59EE60}
AFFINITIES = ("fire", "thunder", "wind", "ice", "dark", "light", "anima")
AFFINITY_ICON_BASE = 0x79
FIRST_FREE_ITEM = 0xBD
FRAME_SIZES = ((16, 16), (16, 32), (32, 32))  # UNIT_ICON_SIZE_*

# include/constants/terrains.h, by terrain id.
TERRAIN_NAMES = (
    "--", "Plains", "Road", "Village", "Village (closed)", "House", "Armory", "Vendor", "Arena",
    "C Room", "Fort", "Gate", "Forest", "Thicket", "Sand", "Desert", "River", "Mountain", "Peak",
    "Bridge", "Drawbridge", "Sea", "Lake", "Floor", "Floor", "Fence", "Wall", "Wall (damaged)",
    "Rubble", "Pillar", "Door", "Throne", "Chest (empty)", "Chest", "Roof", "Gate", "Church",
    "Ruins", "Cliff", "Ballista", "Long Ballista", "Killer Ballista", "Ship (flat)", "Ship (wreck)",
    "Tile", "Stairs", "Stairs", "Glacier", "Arena", "Valley", "Fence", "Snag", "Bridge (snag)",
    "Sky", "Deeps", "Ruins (visitable)", "Inn", "Barrel", "Bone", "Dark", "Water", "Gunnel",
    "Deck", "Brace", "Mast",
)

# Cardinal-bitmask terrain brushes: (id, name, terrain ids painted, terrain ids joined to).
BRUSHES = (
    ("plains", "Plains", (0x01,), (0x01,)),
    ("road", "Road", (0x02,), (0x02, 0x0B, 0x13, 0x14)),
    ("river", "River", (0x10,), (0x10, 0x13, 0x14, 0x15, 0x16)),
    ("forest", "Forest", (0x0C,), (0x0C, 0x0D)),
    ("mountain", "Mountain", (0x11,), (0x11, 0x12)),
)
NORTH, EAST, SOUTH, WEST = 1, 2, 4, 8
NEIGHBOURS = ((NORTH, 0, -1), (EAST, 1, 0), (SOUTH, 0, 1), (WEST, -1, 0))

# (x, y, width, height, first tile) pieces of the 80x72 face in a 32-tile-wide sheet
# (gSprite_Face80x72 in src/face.c).
FACE_PIECES = (
    (8, 0, 64, 32, 0x00), (8, 32, 64, 32, 0x08),
    (8, 64, 32, 8, 0x10), (40, 64, 32, 8, 0x50),
    (0, 48, 8, 16, 0x15), (72, 48, 8, 16, 0x16),
    (0, 64, 8, 8, 0x55), (72, 64, 8, 8, 0x56),
)


class AssetError(Exception):
    """The base ROM is missing or wrong."""


class AssetNotFound(AssetError):
    pass


def png(width, height, rgba):
    """Encode raw RGBA bytes as a PNG."""
    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    stride = width * 4
    rows = b"".join(b"\0" + bytes(rgba[y * stride:(y + 1) * stride]) for y in range(height))
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows, 6)) + chunk(b"IEND", b""))


class Canvas:
    def __init__(self, width, height):
        self.width, self.height = width, height
        self.rgba = bytearray(width * height * 4)

    def tile(self, gfx, index, x, y, palette, hflip=False, vflip=False, opaque=False):
        """Draw 8x8 4bpp tile `index`; colour 0 is transparent unless opaque."""
        data = gfx[index * 32:index * 32 + 32]
        if len(data) < 32:
            return
        for row in range(8):
            for col in range(8):
                colour = data[row * 4 + col // 2] >> (4 * (col & 1)) & 15
                if colour or opaque:
                    px = x + (7 - col if hflip else col)
                    py = y + (7 - row if vflip else row)
                    at = (py * self.width + px) * 4
                    self.rgba[at:at + 4] = palette[colour]

    def png(self):
        return png(self.width, self.height, self.rgba)


class Rom:
    def __init__(self, data):
        self.data = data

    def u16(self, offset):
        return struct.unpack_from("<H", self.data, offset)[0]

    def u32(self, offset):
        return struct.unpack_from("<I", self.data, offset)[0]

    def pointer(self, offset):
        """File offset of the GBA ROM pointer stored at offset, or None."""
        value = self.u32(offset)
        if build_rom.GBA <= value < build_rom.GBA + len(self.data):
            return value - build_rom.GBA
        return None

    def graphics(self, offset):
        """Decompress a header-prefixed blob (LZ77 0x10, or raw type 0)."""
        kind, size = self.data[offset], self.u32(offset) >> 8
        if kind == 0x10:
            return build_rom.lz77_decompress(self.data, offset)
        if kind == 0:
            return bytes(self.data[offset + 4:offset + size])
        raise AssetNotFound(f"unsupported compression {kind:#x}")

    def palette(self, offset, count=16):
        """BGR555 -> list of RGBA byte strings."""
        colours = []
        for i in range(count):
            value = self.u16(offset + 2 * i)
            channels = [(value >> shift & 31) for shift in (0, 5, 10)]
            colours.append(bytes([c << 3 | c >> 2 for c in channels] + [255]))
        return colours


_lock = threading.Lock()


def base_rom_path():
    return os.environ.get("FE8_US_ROM") or build_rom.DEFAULT_BASE_ROM


@lru_cache(maxsize=1)
def _load(path):
    try:
        data = Path(path).read_bytes()
    except OSError as error:
        raise AssetError(f"cannot read base ROM: {error} (set FE8_US_ROM)")
    if hashlib.sha1(data).hexdigest() != build_rom.BASE_SHA1:
        raise AssetError(f"{path} is not the clean FE8 US ROM")
    return Rom(data)


def load():
    with _lock:
        return _load(base_rom_path())


# ---------- Text ----------

def message(rom, msg_id, newline=""):
    """Decode a game message to plain text (control codes dropped, 0x01 -> newline)."""
    pointer = rom.pointer(build_rom.MSG_TABLE + 4 * msg_id)
    if pointer is None or not msg_id:
        return ""
    root = rom.u32(build_rom.HUFFMAN_ROOT_PTR) - build_rom.GBA
    out, node, position = bytearray(), root, 0
    while len(out) < 256:
        bit = rom.data[pointer + position // 8] >> (position % 8) & 1
        position += 1
        value = rom.u32(node)
        node = build_rom.HUFFMAN_NODES + 4 * ((value >> 16) if bit else (value & 0xFFFF))
        value = rom.u32(node)
        if value & 0x80000000:
            low, high = value & 0xFF, value >> 8 & 0xFF
            if not low:
                break
            out.append(low)
            if high:  # single-byte leaves (e.g. newline) do not end the message
                out.append(high)
            node = root
    return "".join(newline if c == 1 else chr(c) for c in out if c == 1 or 0x20 <= c <= 0x7E)


# ---------- Tables ----------

@lru_cache(maxsize=1)
def tilesets():
    """Unique (obj1, obj2, palette, config) combinations used by the chapter table."""
    rom = load()
    found = {}
    for chapter in range(CHAPTER_COUNT):
        record = CHAPTER_TABLE + chapter * CHAPTER_SIZE
        ids = tuple(rom.data[record + 4:record + 8])
        obj1, obj2, palette, config = ids
        if any(rom.pointer(ASSET_TABLE + 4 * i) is None for i in (obj1, palette, config)):
            continue
        found.setdefault(ids, []).append(chapter)
    result = []
    for number, (ids, chapters) in enumerate(found.items(), start=1):
        blob = rom.graphics(rom.pointer(ASSET_TABLE + 4 * ids[3]))
        result.append({"id": number, "obj1": ids[0], "obj2": ids[1], "palette": ids[2],
                       "config": ids[3], "chapters": chapters, "columns": 32, "rows": 32,
                       "terrain": list(blob[0x2000:0x2400])})
    return result


@lru_cache(maxsize=1)
def terrains():
    """Vanilla terrains 0x00..0x40 with their ground-unit bonuses and movement costs."""
    rom = load()

    def signed(offset):
        return struct.unpack_from("<b", rom.data, offset)[0]

    result = []
    for i in range(build_rom.TERRAIN_COUNT):
        name = message(rom, rom.u16(build_rom.TERRAIN_NAME_TABLE + 2 * i)).strip()
        entry = {"id": i, "name": name or TERRAIN_NAMES[i], "label": TERRAIN_NAMES[i]}
        for stat, (ground, _) in build_rom.BONUS_TABLES.items():
            entry[stat] = signed(ground + i)
        entry["costs"] = {group: signed(tables[0] + i) for group, _, tables in build_rom.MOVE_GROUPS}
        result.append(entry)
    return result


@lru_cache(maxsize=32)
def autotile_brushes(tileset_id):
    """16 tiles per brush, indexed by the N/E/S/W bitmask of joined neighbours.

    Learned from the vanilla maps drawn with the same graphics: for every mask the
    most frequent map tile wins (off-map counts as joined). Masks the game never
    uses borrow the closest mask that it does.
    """
    entry = next((t for t in tilesets() if t["id"] == tileset_id), None)
    if entry is None:
        raise AssetNotFound(f"no tileset {tileset_id}")
    rom = load()
    terrain = entry["terrain"]
    chapters = [c for other in tilesets()
                if (other["obj1"], other["config"]) == (entry["obj1"], entry["config"])
                for c in other["chapters"]]
    layouts = set()
    for chapter in chapters:
        layout = rom.pointer(ASSET_TABLE + 4 * rom.data[CHAPTER_TABLE + chapter * CHAPTER_SIZE + 8])
        if layout is not None:
            layouts.add(layout)
    counts = {brush[0]: [dict() for _ in range(16)] for brush in BRUSHES}
    for layout in sorted(layouts):
        blob = rom.graphics(layout)
        width, height = blob[0], blob[1]
        tiles = struct.unpack_from(f"<{width * height}H", blob, 2)
        kinds = [terrain[t >> 2] for t in tiles]
        for brush, _, paints, joins in BRUSHES:
            for at, kind in enumerate(kinds):
                if kind not in paints:
                    continue
                x, y = at % width, at // width
                mask = 0
                for bit, dx, dy in NEIGHBOURS:
                    nx, ny = x + dx, y + dy
                    if not (0 <= nx < width and 0 <= ny < height) or kinds[ny * width + nx] in joins:
                        mask |= bit
                seen = counts[brush][mask]
                seen[tiles[at]] = seen.get(tiles[at], 0) + 1
    result = []
    for brush, name, paints, joins in BRUSHES:
        table = counts[brush]
        sampled = [m for m in range(16) if table[m]]
        if not sampled:
            continue
        if brush == "plains":  # open ground does not auto-tile; "plains" edge art is coastline
            total = {}
            for seen in table:
                for tile, count in seen.items():
                    total[tile] = total.get(tile, 0) + count
            table, sampled = [total] * 16, list(range(16))
        tiles = []
        for mask in range(16):
            near = min(sampled, key=lambda m: (bin(m ^ mask).count("1"), -sum(table[m].values()), m))
            tiles.append(min(table[near], key=lambda t: (-table[near][t], t)))
        result.append({"id": brush, "name": name, "paints": list(paints), "joins": list(joins),
                       "tiles": tiles, "sampled": sampled})
    return result


def _numbered(table, size, number_offset):
    """Ids of a 1-based record table whose records store their own id."""
    rom = load()
    ids = []
    for i in range(1, 256):
        if rom.data[table + (i - 1) * size + number_offset] != i:
            break
        ids.append(i)
    return ids


@lru_cache(maxsize=1)
def items():
    rom = load()
    result = []
    for i in range(1, 256):
        record = ITEM_TABLE + i * ITEM_SIZE
        if rom.data[record + 6] != i:
            break
        # struct ItemData (include/bmitem.h).
        uses, might, hit, weight, crit, reach = rom.data[record + 0x14:record + 0x1A]
        result.append({"id": i, "name": message(rom, rom.u16(record)),
                       "description": message(rom, rom.u16(record + 2), "\n").strip(),
                       "weaponType": rom.data[record + 7], "iconId": rom.data[record + 0x1D],
                       "isWeapon": bool(rom.u32(record + 8) & 1),
                       "uses": uses, "might": might, "hit": hit, "weight": weight, "crit": crit,
                       "minRange": reach >> 4, "maxRange": reach & 15,
                       "price": rom.u16(record + 0x1A), "rank": rom.data[record + 0x1C],
                       "wexp": rom.data[record + 0x20]})
    return result


@lru_cache(maxsize=1)
def characters():
    rom = load()
    result = []
    for i in _numbered(CHARACTER_TABLE, CHARACTER_SIZE, 4):
        record = CHARACTER_TABLE + (i - 1) * CHARACTER_SIZE
        result.append({"id": i, "name": message(rom, rom.u16(record)),
                       "portraitId": rom.u16(record + 6), "affinity": rom.data[record + 9]})
    return result


@lru_cache(maxsize=1)
def classes():
    rom = load()
    result = []
    for i in _numbered(CLASS_TABLE, CLASS_SIZE, 4):
        record = CLASS_TABLE + (i - 1) * CLASS_SIZE
        result.append({"id": i, "name": message(rom, rom.u16(record)),
                       "spriteId": rom.data[record + 6]})
    return result


@lru_cache(maxsize=1)
def sprite_ids():
    rom = load()
    ids = []
    for i in range(128):
        entry = MAP_SPRITE_TABLE + 8 * i
        sheet = rom.pointer(entry + 4)
        if rom.u16(entry + 2) >= len(FRAME_SIZES) or sheet is None or rom.data[sheet] != 0x10:
            break
        ids.append(i)
    return ids


@lru_cache(maxsize=1)
def portrait_ids():
    """Portrait (face) ids with a mug tileset or a class card; 1-based like the game's fid."""
    rom = load()
    ids = []
    for i in range(1, 256):
        entry = PORTRAIT_TABLE + (i - 1) * PORTRAIT_SIZE
        tileset, palette = rom.pointer(entry), rom.pointer(entry + 8)
        if palette is None:
            break
        card = rom.pointer(entry + 16)
        if any(p is not None and rom.data[p] in (0, 0x10) for p in (tileset, card)):
            ids.append(i)
    return ids


# ---------- Images ----------

@lru_cache(maxsize=64)
def tileset_png(tileset_id):
    """512x512 sheet of 32x32 metatiles; map tile value v is metatile v // 4."""
    entry = next((t for t in tilesets() if t["id"] == tileset_id), None)
    if entry is None:
        raise AssetNotFound(f"no tileset {tileset_id}")
    rom = load()

    def asset(index):
        return rom.pointer(ASSET_TABLE + 4 * index)

    gfx = bytearray(rom.graphics(asset(entry["obj1"])))
    if entry["obj2"] and asset(entry["obj2"]) is not None:
        gfx = gfx.ljust(0x4000, b"\0")[:0x4000] + rom.graphics(asset(entry["obj2"]))
    colours = rom.palette(asset(entry["palette"]), 160)
    config = rom.graphics(asset(entry["config"]))
    canvas = Canvas(512, 512)
    for metatile in range(1024):
        for corner in range(4):
            cell = struct.unpack_from("<H", config, metatile * 8 + corner * 2)[0]
            bank = (cell >> 12) % 10
            canvas.tile(gfx, cell & 0x3FF,
                        metatile % 32 * 16 + corner % 2 * 8, metatile // 32 * 16 + corner // 2 * 8,
                        colours[bank * 16:bank * 16 + 16],
                        hflip=bool(cell & 0x400), vflip=bool(cell & 0x800), opaque=True)
    return canvas.png()


@lru_cache(maxsize=512)
def map_sprite_png(sprite_id, faction="player"):
    """First standing frame of a map sprite in the faction's palette."""
    if faction not in MAP_SPRITE_PALETTES:
        raise AssetNotFound(f"unknown faction {faction!r}")
    if sprite_id not in sprite_ids():
        raise AssetNotFound(f"no map sprite {sprite_id}")
    rom = load()
    entry = MAP_SPRITE_TABLE + 8 * sprite_id
    width, height = FRAME_SIZES[rom.u16(entry + 2)]
    gfx = rom.graphics(rom.pointer(entry + 4))
    colours = rom.palette(MAP_SPRITE_PALETTES[faction])
    canvas = Canvas(width, height)
    for index in range(width * height // 64):
        canvas.tile(gfx, index, index % (width // 8) * 8, index // (width // 8) * 8, colours)
    return canvas.png()


@lru_cache(maxsize=256)
def portrait_png(portrait_id, mini=False):
    """80x72 mug, or the 32x32 mini-mug."""
    if portrait_id not in portrait_ids():
        raise AssetNotFound(f"no portrait {portrait_id}")
    rom = load()
    entry = PORTRAIT_TABLE + (portrait_id - 1) * PORTRAIT_SIZE
    colours = rom.palette(rom.pointer(entry + 8))
    if mini:
        chibi = rom.pointer(entry + 4)
        if chibi is None:
            raise AssetNotFound(f"portrait {portrait_id} has no mini-mug")
        gfx = rom.graphics(chibi)
        canvas = Canvas(32, 32)
        for index in range(16):
            canvas.tile(gfx, index, index % 4 * 8, index // 4 * 8, colours)
        return canvas.png()
    canvas = Canvas(80, 72)
    if rom.pointer(entry) is None:  # generic/monster class card: plain 10x9 tiles
        gfx = rom.graphics(rom.pointer(entry + 16))
        for index in range(90):
            canvas.tile(gfx, index, index % 10 * 8, index // 10 * 8, colours)
        return canvas.png()
    gfx = rom.graphics(rom.pointer(entry))
    for x, y, width, height, first in FACE_PIECES:
        for row in range(height // 8):
            for col in range(width // 8):
                canvas.tile(gfx, first + row * 32 + col, x + col * 8, y + row * 8, colours)
    return canvas.png()


def _icon(icon_id, palette_bank):
    rom = load()
    gfx = rom.data[ITEM_ICONS + icon_id * 0x80:ITEM_ICONS + (icon_id + 1) * 0x80]
    colours = rom.palette(ITEM_ICON_PALETTES + 32 * palette_bank)
    canvas = Canvas(16, 16)
    for index in range(4):
        canvas.tile(gfx, index, index % 2 * 8, index // 2 * 8, colours)
    return canvas.png()


@lru_cache(maxsize=256)
def item_icon_png(item_id):
    item = next((i for i in items() if i["id"] == item_id), None)
    if item is None:
        raise AssetNotFound(f"no item {item_id}")
    return _icon(item["iconId"], 0)


@lru_cache(maxsize=8)
def affinity_icon_png(affinity_id):
    """Affinity ids are 1..7 as in CharacterData.affinity."""
    if not 1 <= affinity_id <= len(AFFINITIES):
        raise AssetNotFound(f"no affinity {affinity_id}")
    return _icon(AFFINITY_ICON_BASE + affinity_id, 1)


@lru_cache(maxsize=1)
def vanilla_maps():
    """All valid vanilla FE8 chapter maps decoded from the chapter table."""
    rom = load()
    result = []
    for ch in range(CHAPTER_COUNT):
        rec = CHAPTER_TABLE + ch * CHAPTER_SIZE
        obj1, obj2, pal, cfg = rom.data[rec + 4:rec + 8]
        map_idx = rom.data[rec + 8]
        if any(rom.pointer(ASSET_TABLE + 4 * i) is None for i in (obj1, pal, cfg, map_idx)):
            continue
        try:
            blob = rom.graphics(rom.pointer(ASSET_TABLE + 4 * map_idx))
        except Exception:
            continue
        if len(blob) < 4:
            continue
        w, h = blob[0], blob[1]
        if not (1 <= w <= 64 and 1 <= h <= 64) or len(blob) < 2 + 2 * w * h:
            continue
        title = message(rom, rom.u16(rec + 0x70)).strip() or f"Chapter {ch}"
        result.append({
            "id": f"fe8_ch{ch:02d}",
            "romChapter": ch,
            "name": f"Ch{ch:02d} — {title}",
            "title": title,
            "width": w,
            "height": h,
            "tileset": {"obj1": obj1, "obj2": obj2, "palette": pal, "config": cfg},
        })
    return result


_LEGEND_POOL = (
    [chr(c) for c in range(0x21, 0x7F)]
    + [chr(c) for c in range(0xA1, 0x100)]
    + [chr(c) for c in range(0x100, 0x250)]
)


@lru_cache(maxsize=128)
def vanilla_map_document(map_id):
    """Decode a vanilla FE8 chapter map (`fe8_chNN`) into the studio map JSON format."""
    meta = next((m for m in vanilla_maps() if m["id"] == map_id), None)
    if meta is None:
        raise AssetNotFound(f"no vanilla map {map_id!r}")
    rom = load()
    ch = meta["romChapter"]
    rec = CHAPTER_TABLE + ch * CHAPTER_SIZE
    blob = rom.graphics(rom.pointer(ASSET_TABLE + 4 * rom.data[rec + 8]))
    w, h = blob[0], blob[1]
    tiles = struct.unpack_from(f"<{w * h}H", blob, 2)
    legend = {}
    tile_to_char = {}
    for t in tiles:
        val = t & 0x0FFC
        if val not in tile_to_char:
            ch_key = _LEGEND_POOL[len(tile_to_char)]
            tile_to_char[val] = ch_key
            legend[ch_key] = val
    rows = [
        "".join(tile_to_char[tiles[y * w + x] & 0x0FFC] for x in range(w))
        for y in range(h)
    ]
    return {
        "format": 1,
        "id": meta["id"],
        "name": meta["name"],
        "rom_chapter": ch,
        "source": "base",
        "width": w,
        "height": h,
        "tileset": dict(meta["tileset"]),
        "legend": legend,
        "rows": rows,
    }


@lru_cache(maxsize=1)
def catalog():
    """Read-only vanilla catalog; callers must copy before modifying."""
    return {
        # 0xBD and up are unnamed "Dummy" records: free slots for net-new items.
        "items": [i for i in items() if i["id"] < FIRST_FREE_ITEM],
        "characters": characters(),
        "classes": classes(),
        "portraits": [{"id": i} for i in portrait_ids()],
        "sprites": [{"id": i} for i in sprite_ids()],
        "affinities": [{"id": i, "name": n} for i, n in enumerate(AFFINITIES, start=1)],
        "tilesets": [{k: v for k, v in t.items() if k != "terrain"} for t in tilesets()],
        "maps": vanilla_maps(),
    }
