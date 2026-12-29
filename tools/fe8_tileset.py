"""FE8 static map tilesets (`obj1`/`obj2`) <-> Aseprite-friendly tile sheets.

A project keeps graphics edits in `projects/<slug>/custom_tilesets/<id>/`:
  obj1.png      indexed 16-colour PNG, 256x256 (32x32 8x8 tiles)
  obj2.png      the same, only when the tileset has a second sheet
  tileset.json  name, sourceTilesetId, previewBank, colors (that bank in BGR555)
                and the size of each sheet

An <id> that is a vanilla tileset number edits it in place: its `obj` assets are
repointed, so every tileset sharing one sees the edit. A higher <id> is a clone
("custom tileset"): its tileset.json also holds its own `palette` (160 BGR555),
`terrain` and `brushes`, and maps name it with the virtual asset ids of
virtual_assets(). At build time it gets new gChapterDataAssetTable entries for
whatever differs from its source, and the chapters that use it are patched.
Shared by server/ and tools/build_rom.py. Pure standard library.
"""
import json
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fe8_banim  # noqa: E402
import fe8_tileanim  # noqa: E402

SHEETS = ("obj1", "obj2")
ROLES = ("obj1", "obj2", "palette", "config")
SHEET_TILES = 1024
SHEET_SIZE = 256
VIRTUAL_BASE = 1000  # above every u8 asset id
MAX_CUSTOM_ID = 999
PALETTE_ANIM_FIELD = 10  # ROMChapterData.map.paletteAnimId


class TilesetError(ValueError):
    pass


def _require(condition, message):
    if not condition:
        raise TilesetError(message)


# ---------- Vanilla data ----------

def vanilla_asset(data, index):
    """Decompressed bytes of an LZ77 (or raw type 0) gChapterDataAssetTable entry."""
    offset = fe8_tileanim._asset(data, index)
    _require(offset is not None, f"no asset {index}")
    return fe8_tileanim._graphics(data, offset)


def default_bank(data, entry):
    """The palette bank most metatile corners use."""
    config = vanilla_asset(data, entry["config"])
    counts = [0] * 10
    for (cell,) in struct.iter_unpack("<H", config[:0x2000]):
        if cell & 0x3FF:
            counts[(cell >> 12) % 10] += 1
    return counts.index(max(counts))


def virtual_assets(tileset_id, has_obj2):
    """The ids a map document uses to name a custom tileset."""
    first = VIRTUAL_BASE + 4 * tileset_id
    ids = {role: first + n for n, role in enumerate(ROLES)}
    if not has_obj2:
        ids["obj2"] = 0
    return ids


# ---------- Project files ----------

def tileset_dirs(project):
    """{tileset id: directory} of projects/<slug>/custom_tilesets/<id>/."""
    root = Path(project) / "custom_tilesets"
    if not root.is_dir():
        return {}
    found = {int(child.name): child for child in root.iterdir()
             if child.name.isdigit() and str(int(child.name)) == child.name
             and (child / "tileset.json").is_file()}
    return dict(sorted(found.items()))


def load_info(directory):
    directory = Path(directory)
    label = f"custom_tilesets/{directory.name}/tileset.json"
    try:
        info = json.loads((directory / "tileset.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise TilesetError(f"{label}: {error}")
    _require(isinstance(info, dict) and info.get("format") == 1, f"{label}: unsupported \"format\"")
    _require(type(info.get("sourceTilesetId")) is int, f"{label}: sourceTilesetId must be an integer")
    bank = info.get("previewBank")
    _require(type(bank) is int and 0 <= bank < 10, f"{label}: previewBank must be 0..9")
    colors = info.get("colors")
    _require(isinstance(colors, list) and len(colors) == 16
             and all(type(c) is int and 0 <= c <= 0x7FFF for c in colors),
             f"{label}: colors must be 16 BGR555 integers")
    sheets = info.get("sheets")
    _require(isinstance(sheets, dict) and set(sheets) <= set(SHEETS)
             and all(type(n) is int and 0 <= n <= SHEET_TILES for n in sheets.values()),
             f"{label}: sheets must map obj1/obj2 to a tile count")
    return info


def save_info(directory, info):
    Path(directory).mkdir(parents=True, exist_ok=True)
    (Path(directory) / "tileset.json").write_text(json.dumps(info, indent=2) + "\n",
                                                  encoding="utf-8", newline="\n")


# ---------- Tile sheets ----------

def write_png(path, gfx, colors):
    """Write 4bpp tiles as a 256x256 indexed sheet."""
    pixels = bytearray(fe8_tileanim.tiles_to_pixels(gfx[:SHEET_TILES * 32]))
    pixels += bytes(SHEET_SIZE * SHEET_SIZE - len(pixels))
    Path(path).write_bytes(fe8_banim.encode_indexed_png(
        SHEET_SIZE, SHEET_SIZE, pixels, [fe8_banim.rgb(c) for c in colors]))


def read_png(path, colors, tiles):
    """4bpp tiles of an edited sheet: `tiles` of them, more if something was painted below."""
    path = Path(path)
    try:
        width, height, pixels, _ = fe8_banim.load_sheet(path.read_bytes(), colors)
    except (OSError, fe8_banim.BanimError) as error:
        raise TilesetError(f"{path.name}: {error}")
    _require(width == SHEET_SIZE and height == SHEET_SIZE,
             f"{path.name} is {width}x{height}; it must be {SHEET_SIZE}x{SHEET_SIZE}")
    blob = fe8_tileanim.pixels_to_tiles(pixels, SHEET_TILES)
    used = (len(blob.rstrip(b"\0")) + 31) // 32
    return blob[:max(tiles, used) * 32]


def sheet_owner(data, project, tileset_id, sheet):
    """(directory, info) holding the edited PNG a tileset uses for `sheet`, or None.

    A clone only reads its own. Vanilla tilesets share the edit of an asset, their own first.
    """
    dirs = tileset_dirs(project)
    entries = {t["id"]: t for t in fe8_tileanim.tilesets(data)}
    if tileset_id in entries:
        asset = entries[tileset_id][sheet]
        candidates = [i for i in [tileset_id, *dirs] if i in entries and entries[i][sheet] == asset]
    else:
        candidates = [tileset_id]
    for candidate in candidates:
        directory = dirs.get(candidate)
        if directory and (directory / f"{sheet}.png").is_file():
            info = load_info(directory)
            if sheet in info["sheets"]:
                return directory, info
    return None


def source_entry(data, project, tileset_id):
    """(vanilla tileset entry a tileset is based on, its clone info or None)."""
    entries = {t["id"]: t for t in fe8_tileanim.tilesets(data)}
    if tileset_id in entries:
        return entries[tileset_id], None
    directory = tileset_dirs(project).get(tileset_id)
    _require(directory is not None, f"no tileset {tileset_id}")
    info = load_info(directory)
    _require(info["sourceTilesetId"] in entries,
             f"custom_tilesets/{tileset_id}: unknown source tileset {info['sourceTilesetId']}")
    return entries[info["sourceTilesetId"]], info


def sheet_gfx(data, project, tileset_id, sheet):
    """Current 4bpp tiles of one sheet, or None when the tileset has no such sheet."""
    entry, _ = source_entry(data, project, tileset_id)
    if not entry[sheet] or fe8_tileanim._asset(data, entry[sheet]) is None:
        return None
    owner = sheet_owner(data, project, tileset_id, sheet)
    if owner is None:
        return vanilla_asset(data, entry[sheet])
    directory, info = owner
    return read_png(directory / f"{sheet}.png", info["colors"], info["sheets"][sheet])


def combined_gfx(data, project, tileset_id):
    """The graphics as the map loads them (obj2 at tile 0x200)."""
    gfx, second = sheet_gfx(data, project, tileset_id, "obj1"), sheet_gfx(data, project, tileset_id, "obj2")
    return gfx if second is None else gfx.ljust(0x4000, b"\0")[:0x4000] + second


# ---------- ROM packing ----------

def build(rom, project, compress, known_terrains):
    """Compile the project's tileset graphics into `rom` (build_rom.Rom).

    Returns (repointed vanilla asset ids, custom tilesets by virtual id tuple,
    addresses of the new asset entries, numbered from fe8_tileanim.ASSET_COUNT).
    """
    data = rom.base
    entries = {t["id"]: t for t in fe8_tileanim.tilesets(data)}
    edits, clones, new, numbers = {}, {}, [], {}
    dirs = tileset_dirs(project)

    for tileset_id, directory in dirs.items():
        if tileset_id not in entries:
            continue
        info = load_info(directory)
        for sheet in SHEETS:
            asset = entries[tileset_id][sheet]
            if sheet not in info["sheets"] or not (directory / f"{sheet}.png").is_file() or not asset:
                continue
            blob = read_png(directory / f"{sheet}.png", info["colors"], info["sheets"][sheet])
            if blob != vanilla_asset(data, asset):
                _require(edits.setdefault(asset, blob) == blob,
                         f"custom_tilesets/{tileset_id}: {sheet}.png conflicts with another tileset "
                         f"sharing asset {asset}")
    for asset, blob in sorted(edits.items()):
        rom.repoint("gChapterDataAssetTable", fe8_tileanim.ASSET_TABLE, asset, rom.alloc(compress(blob)))

    def current(role, asset):
        """What the (possibly already edited) asset entry holds in the ROM being built."""
        offset = rom.u32(fe8_tileanim.ASSET_TABLE + 4 * asset) - fe8_tileanim.GBA
        if role == "palette":
            return bytes(rom.data[offset:offset + 320])
        return fe8_tileanim._graphics(rom.data, offset)

    def place(role, asset, blob):
        if current(role, asset) == blob:
            return asset
        key = role == "palette", blob
        if key not in numbers:
            numbers[key] = fe8_tileanim.ASSET_COUNT + len(new)
            _require(numbers[key] <= fe8_tileanim.MAX_ASSET_ID, "too many custom tileset assets")
            new.append(rom.alloc(blob if role == "palette" else compress(blob)))
        return numbers[key]

    for tileset_id in dirs:
        if tileset_id in entries:
            continue
        label = f"custom_tilesets/{tileset_id}"
        _require(len(entries) < tileset_id <= MAX_CUSTOM_ID, f"{label}: bad tileset id")
        source, info = source_entry(data, project, tileset_id)
        palette = info.get("palette")
        _require(isinstance(palette, list) and len(palette) == 160
                 and all(type(c) is int and 0 <= c <= 0x7FFF for c in palette),
                 f"{label}: palette must be 160 BGR555 integers")
        config = bytearray(vanilla_asset(data, source["config"]))
        for key, terrain in info.get("terrain", {}).items():
            _require(key.isdigit() and int(key) < 1024, f"{label}: bad metatile {key!r}")
            _require(terrain in known_terrains, f"{label}: metatile {key} uses undefined terrain {terrain!r}")
            config[0x2000 + int(key)] = terrain
        assets = {"obj2": 0}
        for sheet in SHEETS:
            if not source[sheet] or fe8_tileanim._asset(data, source[sheet]) is None:
                continue
            _require((dirs[tileset_id] / f"{sheet}.png").is_file() and sheet in info["sheets"],
                     f"{label}: {sheet}.png is missing")
            blob = read_png(dirs[tileset_id] / f"{sheet}.png", info["colors"], info["sheets"][sheet])
            assets[sheet] = place(sheet, source[sheet], blob)
        assets["palette"] = place("palette", source["palette"], struct.pack("<160H", *palette))
        assets["config"] = place("config", source["config"], bytes(config))
        virtual = virtual_assets(tileset_id, bool(assets["obj2"]))
        clones[tuple(virtual[r] for r in ROLES)] = {
            "id": tileset_id, "name": info.get("name"), "source": source["id"],
            "assets": {r: assets[r] for r in ROLES}, "config": bytes(config), "chapters": []}
    return sorted(edits), clones, new


def patch_chapter(rom, slot, clone):
    """Point ROM chapter `slot` at a custom tileset (animations follow its source)."""
    record = fe8_tileanim.CHAPTER_TABLE + slot * fe8_tileanim.CHAPTER_SIZE
    source = fe8_tileanim.tileset(rom.base, clone["source"])
    if slot not in source["chapters"]:
        # The slot's own animations were drawn for another tileset.
        anim = next(iter(fe8_tileanim.tileset_anim_ids(rom.base, clone["source"])), 0)
        palette_anim = rom.base[fe8_tileanim.CHAPTER_TABLE + PALETTE_ANIM_FIELD
                                + source["chapters"][0] * fe8_tileanim.CHAPTER_SIZE]
        rom.data[record + fe8_tileanim.OBJ_ANIM_FIELD] = anim
        rom.data[record + PALETTE_ANIM_FIELD] = palette_anim
    rom.data[record + 4:record + 8] = bytes(clone["assets"][r] for r in ROLES)


def retarget_anims(pending, clone_slots):
    """Project tile animations follow the tileset a chapter now uses, not its slot's.

    `pending` is what fe8_tileanim.build returned; `clone_slots` is {slot: source tileset}.
    """
    entries, slots = pending
    for slot, source in clone_slots.items():
        if slot in slots and "chapter" not in slots[slot]["target"]:
            del slots[slot]
        if slot not in slots:
            for entry, _ in entries:
                if entry["target"] == {"tileset": source}:
                    slots[slot] = entry
