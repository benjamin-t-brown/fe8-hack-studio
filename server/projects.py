"""Multi-project storage: each projects/<slug>/ is an overlay over the vanilla FE8 catalog."""
import os
import re
import shutil
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "server"))
import build_rom  # noqa: E402
import fe8_tileset  # noqa: E402
import rom_assets  # noqa: E402
from assets import AssetsMixin  # noqa: E402
from campaign import CampaignMixin  # noqa: E402
from characters import CharactersMixin  # noqa: E402
from classes import ClassesMixin  # noqa: E402
from scripts import ScriptMixin  # noqa: E402
from storage import (ID_PATTERN, RESERVED, NotFound, ProjectError, check_id, now,  # noqa: E402
                     Unavailable, read_json, require_object, write_json)

STARTER_DIR = ROOT / "project"
ROM_NAME = "MyHack.gba"
DEFAULT_NATIVE_EXE = "C:/progs/super-sacred-stones/build-windows/fe8.exe"

TEMPLATES = ("vanilla", "starter")
FOLDER_KINDS = ("maps", "scripts", "items", "units", "portraits", "sprites")
DEFAULT_STATE = {"activeApp": "projects", "chapter": None, "map": None, "floor": 0,
                 "zoom": 1, "pan": {"x": 0, "y": 0}, "tool": "brush"}


def native_region(exe):
    """FE8_REGION the engine was configured with, or None when its CMake cache is not beside it."""
    try:
        cache = (exe.parent / "CMakeCache.txt").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    found = re.search(r"^FE8_REGION:\w+=(\w+)", cache, re.MULTILINE)
    return found[1].lower() if found else None


def check_grid(grid, label):
    """A tile grid is `rows` of legend characters matching width x height."""
    width, height = grid.get("width"), grid.get("height")
    rows, legend = grid.get("rows"), grid.get("legend")
    if not (isinstance(width, int) and isinstance(height, int) and 1 <= width <= 64 and 1 <= height <= 64):
        raise ProjectError(f"{label}: width and height must be 1..64")
    if not (isinstance(legend, dict) and all(
            isinstance(t, int) and 0 <= t < 4096 and t % 4 == 0 for t in legend.values())):
        raise ProjectError(f"{label}: legend must map characters to tile values")
    if not (isinstance(rows, list) and len(rows) == height and all(
            isinstance(r, str) and len(r) == width and all(c in legend for c in r) for r in rows)):
        raise ProjectError(f"{label}: rows do not match {width}x{height} and the legend")


def check_tree(kind, nodes):
    if not isinstance(nodes, list):
        raise ProjectError(f"folders.{kind} must be a list")
    by_id = {}
    for node in nodes:
        if not (isinstance(node, dict) and isinstance(node.get("id"), str)
                and isinstance(node.get("name"), str) and node.get("kind") in ("folder", "asset")
                and isinstance(node.get("parentId"), (str, type(None)))):
            raise ProjectError(f"folders.{kind}: each node needs id, name, kind and parentId")
        if node["id"] in by_id:
            raise ProjectError(f"folders.{kind}: duplicate id {node['id']!r}")
        by_id[node["id"]] = node
    for node in nodes:
        seen = {node["id"]}
        parent = node["parentId"]
        while parent is not None:
            if parent not in by_id or by_id[parent]["kind"] != "folder" or parent in seen:
                raise ProjectError(f"folders.{kind}: bad parent for {node['id']!r}")
            seen.add(parent)
            parent = by_id[parent]["parentId"]


def check_brushes(brushes):
    """Custom auto-tile brushes: 16 tiles indexed by the N/E/S/W neighbour mask."""
    if not isinstance(brushes, list) or len(brushes) > 64:
        raise ProjectError("brushes must be a list")
    seen = set()
    for brush in brushes:
        if not (isinstance(brush, dict) and set(brush) == {"id", "name", "paints", "joins", "tiles"}):
            raise ProjectError("each brush needs exactly id, name, paints, joins and tiles")
        if not isinstance(brush["id"], str) or check_id(brush["id"]) in seen:
            raise ProjectError(f"duplicate or bad brush id {brush['id']!r}")
        seen.add(brush["id"])
        if not (isinstance(brush["name"], str) and 1 <= len(brush["name"].strip()) <= 24):
            raise ProjectError("brush name must be 1-24 characters")
        for key in ("paints", "joins"):
            ids = brush[key]
            if not (isinstance(ids, list) and ids and all(
                    type(i) is int and 0 <= i <= build_rom.TERRAIN_MAX_ID for i in ids)):
                raise ProjectError(f"brush {key} must be a non-empty list of terrain ids")
        tiles = brush["tiles"]
        if not (isinstance(tiles, list) and len(tiles) == 16 and all(
                type(t) is int and 0 <= t < 4096 and t % 4 == 0 for t in tiles)):
            raise ProjectError("brush tiles must be 16 tile values")


class ProjectStore(CampaignMixin, CharactersMixin, ClassesMixin, ScriptMixin, AssetsMixin):
    def __init__(self, root=None):
        self.root = Path(root or os.environ.get("FE8_PROJECTS_DIR") or ROOT / "projects")
        self.lock = threading.RLock()

    def path(self, slug):
        directory = self.root / check_id(slug)
        if not (directory / "project.json").is_file():
            raise NotFound(f"no project {slug!r}")
        return directory

    def summary(self, slug):
        directory = self.path(slug)
        meta = read_json(directory / "project.json")
        return {**meta, "slug": slug,
                "chapters": len(list((directory / "chapters").glob("*.json"))),
                "maps": len(list((directory / "maps").glob("*.json")))}

    def update_metadata(self, slug, patch):
        if not isinstance(patch, dict):
            raise ProjectError("metadata must be a JSON object")
        with self.lock:
            directory = self.path(slug)
            meta = read_json(directory / "project.json")
            if "name" in patch:
                meta["name"] = self._name(patch["name"])
                campaign_path = directory / "campaign.json"
                if campaign_path.is_file():
                    campaign = read_json(campaign_path)
                    campaign["name"] = meta["name"]
                    write_json(campaign_path, campaign)
            for field, limit in (("author", 80), ("version", 32), ("description", 500)):
                if field in patch:
                    val = patch[field]
                    if val is None:
                        meta.pop(field, None)
                    elif isinstance(val, str):
                        cleaned = val.strip()
                        if len(cleaned) > limit:
                            raise ProjectError(f"{field} must be at most {limit} characters")
                        if cleaned:
                            meta[field] = cleaned
                        else:
                            meta.pop(field, None)
                    else:
                        raise ProjectError(f"{field} must be a string")
            meta["updated"] = now()
            write_json(directory / "project.json", meta)
            return self.summary(slug)

    def list(self):
        with self.lock:
            if not self.root.is_dir():
                return []
            slugs = sorted(p.name for p in self.root.iterdir()
                           if ID_PATTERN.fullmatch(p.name) and (p / "project.json").is_file())
            return [self.summary(s) for s in slugs]

    def _new_slug(self, name):
        base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:48] or "project"
        if base in RESERVED:
            base += "-project"
        slug, number = base, 1
        while (self.root / slug).exists():
            number += 1
            slug = f"{base}-{number}"
        return slug

    @staticmethod
    def _name(name):
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 80:
            raise ProjectError("project name must be 1-80 characters")
        return name.strip()

    def create(self, name, template="vanilla"):
        name = self._name(name)
        if template not in TEMPLATES:
            raise ProjectError(f"template must be one of {', '.join(TEMPLATES)}")
        with self.lock:
            slug = self._new_slug(name)
            directory = self.root / slug
            (directory / "chapters").mkdir(parents=True)
            (directory / "maps").mkdir()
            if template == "starter":
                self._copy_starter(directory)
                campaign = read_json(directory / "campaign.json")
                campaign["name"] = name
            else:
                campaign = {"format": 1, "name": name, "region": "us", "chapters": [], "flags": {}}
                write_json(directory / "units.json", {"format": 1, "units": {}})
                write_json(directory / "items.json", {"format": 1, "items": {}})
                write_json(directory / "text.json", {"format": 1, "strings": {}, "dialogue": {}})
                folders = self._vanilla_folders()
                write_json(directory / "folders.json", folders)
                if any(n["kind"] == "asset" for n in folders["maps"]):
                    first_map = next(n["id"] for n in folders["maps"] if n["kind"] == "asset")
                    write_json(directory / "state.json", {**DEFAULT_STATE, "map": first_map})
            write_json(directory / "campaign.json", campaign)
            stamp = now()
            write_json(directory / "project.json", {
                "format": 1, "name": name, "template": template, "created": stamp, "updated": stamp})
            return self.summary(slug)

    @staticmethod
    def _vanilla_folders():
        """Build default virtual folder tree containing all vanilla FE8 maps."""
        folders = {kind: [] for kind in FOLDER_KINDS}
        try:
            vmaps = rom_assets.vanilla_maps()
        except rom_assets.AssetError:
            return folders
        if vmaps:
            folders["maps"].append({"id": "dir_vanilla_fe8", "name": "Vanilla Sacred Stones", "kind": "folder", "parentId": None})
            for m in vmaps:
                folders["maps"].append({
                    "id": m["id"],
                    "name": m["name"],
                    "kind": "asset",
                    "parentId": "dir_vanilla_fe8",
                    "badge": "FE8",
                    "meta": f"{m['width']}x{m['height']}",
                })
        return folders

    def _copy_starter(self, directory):
        """Copy project/, splitting each chapter's inline map into maps/<id>.json."""
        for file_name in ("campaign.json", "units.json", "items.json", "text.json"):
            shutil.copyfile(STARTER_DIR / file_name, directory / file_name)
        folders = {kind: [] for kind in FOLDER_KINDS}
        for source in sorted((STARTER_DIR / "chapters").glob("*.json")):
            chapter = read_json(source)
            key = chapter["id"]
            write_json(directory / "maps" / f"{key}.json",
                       {"format": 1, "id": key, **chapter["map"]})
            chapter["map"] = key
            write_json(directory / "chapters" / source.name, chapter)
            folders["maps"].append({"id": key, "name": key, "kind": "asset", "parentId": None})
        write_json(directory / "folders.json", folders)

    def duplicate(self, slug, name=None):
        with self.lock:
            source = self.path(slug)
            meta = read_json(source / "project.json")
            name = self._name(name if name is not None else f"{meta['name'][:73]} (Copy)")
            new_slug = self._new_slug(name)
            target = self.root / new_slug
            shutil.copytree(source, target)
            stamp = now()
            write_json(target / "project.json", {**meta, "name": name, "created": stamp, "updated": stamp})
            campaign = read_json(target / "campaign.json")
            write_json(target / "campaign.json", {**campaign, "name": name})
            return self.summary(new_slug)

    def delete(self, slug):
        with self.lock:
            shutil.rmtree(self.path(slug))

    def _touch(self, directory):
        meta = read_json(directory / "project.json")
        write_json(directory / "project.json", {**meta, "updated": now()})

    # ---------- Workspace state & virtual folders ----------

    def get_state(self, slug):
        with self.lock:
            return {**DEFAULT_STATE, **read_json(self.path(slug) / "state.json", {})}

    def put_state(self, slug, state):
        require_object(state)
        with self.lock:
            directory = self.path(slug)
            merged = {**DEFAULT_STATE, **state}
            write_json(directory / "state.json", merged)
            return merged

    def get_folders(self, slug):
        with self.lock:
            directory = self.path(slug)
            stored = read_json(directory / "folders.json", {})
            result = {kind: stored.get(kind, []) for kind in FOLDER_KINDS}
            if not result["maps"] and read_json(directory / "project.json", {}).get("template") == "vanilla":
                result["maps"] = self._vanilla_folders()["maps"]
            return result

    def put_folders(self, slug, folders):
        """Replace the trees of the asset kinds present in the request."""
        require_object(folders)
        for kind, nodes in folders.items():
            if kind not in FOLDER_KINDS:
                raise ProjectError(f"unknown asset kind {kind!r}")
            check_tree(kind, nodes)
        with self.lock:
            merged = {**self.get_folders(slug), **folders}
            write_json(self.path(slug) / "folders.json", merged)
            return merged

    # ---------- Chapters & maps ----------

    def get_document(self, slug, group, key):
        with self.lock:
            path = self.path(slug) / group / f"{check_id(key)}.json"
            if path.is_file():
                return read_json(path)
            if group == "maps":
                try:
                    return rom_assets.vanilla_map_document(key)
                except rom_assets.AssetError:
                    pass
            raise NotFound(f"{key}.json not found")

    def put_document(self, slug, group, key, data):
        require_object(data)
        check_id(key)
        if data.get("id", key) != key:
            raise ProjectError("body id does not match the URL")
        data = {"format": 1, **data, "id": key}
        if group == "maps":
            floors = data.get("floors", [])
            if not (isinstance(floors, list) and all(isinstance(f, dict) for f in floors)):
                raise ProjectError("floors must be a list of objects")
            if "rows" in data:
                check_grid(data, f"map {key}")
            for number, floor in enumerate(floors, start=1):
                check_grid(floor, f"map {key} floor {number}")
        with self.lock:
            directory = self.path(slug)
            write_json(directory / group / f"{key}.json", data)
            if group == "chapters":
                campaign = read_json(directory / "campaign.json")
                if key not in campaign["chapters"]:
                    campaign["chapters"].append(key)
                    write_json(directory / "campaign.json", campaign)
            self._touch(directory)
            return data

    # ---------- Unit templates & item keys ----------

    def get_data(self, slug, group):
        with self.lock:
            return read_json(self.path(slug) / f"{group}.json", {"format": 1, group: {}})

    def put_data(self, slug, group, data):
        require_object(data)
        entries = data.get(group)
        if not (isinstance(entries, dict) and all(isinstance(e, dict) for e in entries.values())):
            raise ProjectError(f"body needs an object named {group!r}")
        with self.lock:
            directory = self.path(slug)
            data = {"format": 1, group: entries}
            write_json(directory / f"{group}.json", data)
            self._touch(directory)
            return data

    # ---------- Terrains ----------

    def _terrain_overrides(self, directory):
        return read_json(directory / "terrains.json", {}).get("terrains", {})

    def get_terrains(self, slug):
        with self.lock:
            overrides = self._terrain_overrides(self.path(slug))
        return {"format": 1, "terrains": overrides, "vanilla": rom_assets.terrains(),
                "groups": [{"id": g, "label": label} for g, label, _ in build_rom.MOVE_GROUPS],
                "firstNewId": build_rom.TERRAIN_COUNT, "maxId": build_rom.TERRAIN_MAX_ID}

    def put_terrains(self, slug, data):
        """Replace all overrides. Values equal to vanilla are dropped (Reset to Vanilla)."""
        require_object(data)
        try:
            entries = build_rom.check_terrains(data.get("terrains"))
        except build_rom.BuildError as error:
            raise ProjectError(str(error))
        vanilla = rom_assets.terrains()
        stored = {}
        for number, entry in sorted(entries.items()):
            if number < len(vanilla):
                base = vanilla[number]
                entry = {k: v for k, v in entry.items() if k != "costs" and v != base[k]}
                costs = {g: c for g, c in entries[number].get("costs", {}).items() if c != base["costs"][g]}
                if costs:
                    entry["costs"] = costs
                if not entry:
                    continue
            stored[str(number)] = entry
        with self.lock:
            directory = self.path(slug)
            paths = [(path.stem, path) for path in sorted((directory / "tilesets").glob("*.json"))]
            paths += [(str(i), folder / "tileset.json")
                      for i, folder in fe8_tileset.tileset_dirs(directory).items()]
            for name, path in paths:
                for terrain in read_json(path).get("terrain", {}).values():
                    if terrain >= len(vanilla) and str(terrain) not in stored:
                        raise ProjectError(f"terrain {terrain:#04x} is still used by tileset {name}")
            write_json(directory / "terrains.json", {"format": 1, "terrains": stored})
            self._touch(directory)
        return self.get_terrains(slug)

    def terrain_names(self, slug):
        """Display name per terrain id, including the project's renames and additions."""
        with self.lock:
            overrides = self._terrain_overrides(self.path(slug))
        names = list(rom_assets.TERRAIN_NAMES)
        for key, entry in sorted(overrides.items(), key=lambda pair: int(pair[0])):
            number = int(key)
            names += [f"Terrain {i}" for i in range(len(names), number + 1)]
            names[number] = entry.get("name", names[number])
        return names

    # ---------- Tileset configs ----------

    @staticmethod
    def _custom_entry(tileset_id, info):
        """A cloned tileset shaped like a rom_assets.tilesets() entry."""
        source = next((t for t in rom_assets.tilesets() if t["id"] == info["sourceTilesetId"]), None)
        if source is None:
            raise ProjectError(f"tileset {tileset_id}: unknown source tileset")
        return {**source, **fe8_tileset.virtual_assets(tileset_id, bool(source["obj2"])),
                "id": tileset_id, "chapters": [], "custom": True,
                "name": info.get("name") or f"Tileset {tileset_id}", "sourceTilesetId": source["id"]}

    def _tileset(self, slug, tileset_id):
        entry = next((t for t in rom_assets.tilesets() if t["id"] == tileset_id), None)
        if entry is not None:
            return entry
        with self.lock:
            folder = fe8_tileset.tileset_dirs(self.path(slug)).get(tileset_id)
            if folder is None:
                raise NotFound(f"no tileset {tileset_id}")
            try:
                return self._custom_entry(tileset_id, fe8_tileset.load_info(folder))
            except fe8_tileset.TilesetError as error:
                raise ProjectError(str(error))

    def _tileset_doc_path(self, slug, tileset_id):
        """Where a tileset's terrain, brush and palette overrides live."""
        if any(t["id"] == tileset_id for t in rom_assets.tilesets()):
            return self.path(slug) / "tilesets" / f"{tileset_id}.json"
        return self.path(slug) / "custom_tilesets" / str(tileset_id) / "tileset.json"

    def get_tileset_config(self, slug, tileset_id):
        entry = self._tileset(slug, tileset_id)
        with self.lock:
            stored = read_json(self._tileset_doc_path(slug, tileset_id), {})
        return {"format": 1, "tileset": tileset_id, "config": entry["config"],
                "shared": [t["id"] for t in rom_assets.tilesets()
                           if t["config"] == entry["config"] and t["id"] != tileset_id],
                "terrain": stored.get("terrain", {}), "brushes": stored.get("brushes", [])}

    def put_tileset_config(self, slug, tileset_id, data):
        """Save one tileset's brushes and the terrain assignments of its config.

        Tilesets sharing a config share its terrain table in the ROM, so the
        assignments are written to each of them.
        """
        require_object(data)
        entry = self._tileset(slug, tileset_id)
        current = self.get_tileset_config(slug, tileset_id)
        terrain = data.get("terrain", current["terrain"])
        brushes = data.get("brushes", current["brushes"])
        with self.lock:
            directory = self.path(slug)
            known = set(range(build_rom.TERRAIN_COUNT)) | {int(k) for k in self._terrain_overrides(directory)}
            vanilla = entry["terrain"]
            if not (isinstance(terrain, dict) and all(
                    k.isdigit() and str(int(k)) == k and int(k) < 1024 and type(v) is int and v in known
                    for k, v in terrain.items())):
                raise ProjectError("terrain must map metatiles 0..1023 to defined terrain ids")
            terrain = {k: v for k, v in sorted(terrain.items(), key=lambda p: int(p[0]))
                       if v != vanilla[int(k)]}
            check_brushes(brushes)
            if entry.get("custom"):
                path = self._tileset_doc_path(slug, tileset_id)
                write_json(path, {**read_json(path), "terrain": terrain, "brushes": brushes})
            for other in rom_assets.tilesets():
                if other["config"] != entry["config"]:
                    continue
                path = directory / "tilesets" / f"{other['id']}.json"
                existing = read_json(path, {})
                kept = brushes if other["id"] == tileset_id else existing.get("brushes", [])
                kept_pal = existing.get("palette")
                if terrain or kept or kept_pal:
                    doc = {"format": 1, "tileset": other["id"], "config": entry["config"],
                           "terrain": terrain, "brushes": kept}
                    if kept_pal:
                        doc["palette"] = kept_pal
                        doc["paletteAsset"] = other["palette"]
                    write_json(path, doc)
                else:
                    path.unlink(missing_ok=True)
            self._touch(directory)
        return self.get_tileset_config(slug, tileset_id)

    @staticmethod
    def _bgr555_to_hex(c):
        r, g, b = (c & 0x1F) * 255 // 31, ((c >> 5) & 0x1F) * 255 // 31, ((c >> 10) & 0x1F) * 255 // 31
        return f"#{r:02x}{g:02x}{b:02x}"

    @staticmethod
    def _hex_to_bgr555(value):
        if not isinstance(value, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
            raise ProjectError(f"invalid hex color {value!r} (expected #RRGGBB)")
        r, g, b = int(value[1:3], 16), int(value[3:5], 16), int(value[5:7], 16)
        return (r >> 3) | ((g >> 3) << 5) | ((b >> 3) << 10)

    def get_tileset_palette(self, slug, tileset_id):
        entry = self._tileset(slug, tileset_id)
        vanilla = rom_assets.tileset_palette_bgr555(entry.get("sourceTilesetId", tileset_id))
        with self.lock:
            stored = read_json(self._tileset_doc_path(slug, tileset_id), {})
        custom = stored.get("palette")
        active = custom if isinstance(custom, list) and len(custom) == 160 else vanilla
        return {
            "tileset": tileset_id,
            "paletteAsset": entry["palette"],
            "shared": [t["id"] for t in rom_assets.tilesets()
                       if t["palette"] == entry["palette"] and t["id"] != tileset_id],
            "vanilla": [self._bgr555_to_hex(c) for c in vanilla],
            "colors": [self._bgr555_to_hex(c) for c in active],
            "edited": active != vanilla,
        }

    def put_tileset_palette(self, slug, tileset_id, data):
        require_object(data)
        entry = self._tileset(slug, tileset_id)
        vanilla = rom_assets.tileset_palette_bgr555(entry.get("sourceTilesetId", tileset_id))
        raw_colors = data.get("colors")
        if raw_colors is None:
            bgr = None
        else:
            if not isinstance(raw_colors, list) or len(raw_colors) != 160:
                raise ProjectError("colors must be a list of 160 #RRGGBB hex strings (or null to reset)")
            bgr = [self._hex_to_bgr555(c) for c in raw_colors]
            if bgr == vanilla:
                bgr = None
        with self.lock:
            directory = self.path(slug)
            if entry.get("custom"):
                path = self._tileset_doc_path(slug, tileset_id)
                write_json(path, {**read_json(path), "palette": bgr or vanilla})
            for other in rom_assets.tilesets():
                if other["palette"] != entry["palette"]:
                    continue
                path = directory / "tilesets" / f"{other['id']}.json"
                existing = read_json(path, {})
                terrain = existing.get("terrain", {})
                brushes = existing.get("brushes", [])
                if bgr or terrain or brushes:
                    doc = {"format": 1, "tileset": other["id"], "config": other["config"],
                           "terrain": terrain, "brushes": brushes}
                    if bgr:
                        doc["palette"] = bgr
                        doc["paletteAsset"] = other["palette"]
                    write_json(path, doc)
                else:
                    path.unlink(missing_ok=True)
            self._recolor_sheets(slug, tileset_id)
            self._touch(directory)
        return self.get_tileset_palette(slug, tileset_id)

    def project_tileset_png(self, slug, tileset_id):
        entry = self._tileset(slug, tileset_id)
        source = entry.get("sourceTilesetId", tileset_id)
        with self.lock:
            stored = read_json(self._tileset_doc_path(slug, tileset_id), {})
            gfx = self._edited_gfx(slug, tileset_id)
        custom = stored.get("palette")
        custom = tuple(custom) if isinstance(custom, list) and len(custom) == 160 else None
        if custom is not None and list(custom) == rom_assets.tileset_palette_bgr555(source):
            custom = None  # a clone's untouched copy renders exactly like the vanilla sheet
        if custom is None and gfx is None:
            return rom_assets.tileset_png(source)
        return rom_assets.tileset_png_custom(source, custom, gfx)

    def tilesets(self, slug):
        """Vanilla and cloned tilesets with the project's terrain assignments applied."""
        entries = list(rom_assets.tilesets())
        with self.lock:
            for tileset_id, folder in fe8_tileset.tileset_dirs(self.path(slug)).items():
                if tileset_id <= len(rom_assets.tilesets()):
                    continue
                try:
                    entries.append(self._custom_entry(tileset_id, fe8_tileset.load_info(folder)))
                except (ProjectError, fe8_tileset.TilesetError):
                    continue  # the build reports it
        result = []
        for entry in entries:
            terrain = list(entry["terrain"])
            for metatile, number in self.get_tileset_config(slug, entry["id"])["terrain"].items():
                terrain[int(metatile)] = number
            result.append({**entry, "terrain": terrain})
        return result

    def brushes(self, slug, tileset_id):
        """Custom brushes first (they win terrain ownership), then the other vanilla ones."""
        custom = self.get_tileset_config(slug, tileset_id)["brushes"]
        replaced = {b["id"] for b in custom}
        source = self._tileset(slug, tileset_id).get("sourceTilesetId", tileset_id)
        return ([{**b, "source": "project"} for b in custom]
                + [{**b, "source": "base"} for b in rom_assets.autotile_brushes(source)
                   if b["id"] not in replaced])

    # ---------- Build ----------

    def build(self, slug, base_rom, chapter=None, native=False, playtest=False):
        """Compile the project into projects/<slug>/build/ with tools/build_rom.py.

        With `chapter`, MyHack.gba quick-boots: New Game jumps straight to it.
        """
        if chapter is not None:
            if not isinstance(chapter, str):
                raise ProjectError("chapter must be a chapter id")
            check_id(chapter)
        started = time.monotonic()
        with self.lock:
            directory = self.path(slug)
            try:
                hooks, patch_size = build_rom.build(
                    base_rom, directory, directory / "build", chapter, native, playtest=playtest)
            except build_rom.BuildError as error:
                raise self._build_error(str(error), started)
            except (KeyError, TypeError, ValueError, struct.error) as error:
                raise self._build_error(f"invalid project data: {type(error).__name__}: {error}", started)
        warnings = list(hooks["script_warnings"])
        if chapter is not None and hooks["quick_boot"] is None:
            reason = ("is past ROM chapter slot 1, which the native engine cannot quick-boot"
                      if native and chapter in hooks["chapters"]
                      else "has no ROM chapter slot (or is cutscene-only)")
            warnings.append(f"{chapter} {reason}, so the ROM boots from New Game")
        return {"status": "ok", "elapsedMs": round((time.monotonic() - started) * 1000),
                "chapters": sorted(hooks["chapters"]), "patchSize": patch_size,
                "romSha1": hooks["rom_sha1"], "quickBoot": hooks["quick_boot"],
                "warnings": warnings, "errors": [],
                "romUrl": f"/api/projects/{slug}/rom/{ROM_NAME}"}

    @staticmethod
    def _build_error(text, started):
        error = ProjectError(text)
        error.details = {"status": "error", "errors": text.splitlines(), "warnings": [],
                         "elapsedMs": round((time.monotonic() - started) * 1000)}
        return error

    def rom_bytes(self, slug):
        with self.lock:
            path = self.path(slug) / "build" / ROM_NAME
            if not path.is_file():
                raise NotFound("the project has not been built yet")
            return path.read_bytes()

    # ---------- Native engine playtest ----------

    def launch_native(self, slug, base_rom, chapter=None, dry_run=False):
        """Build, then start super-sacred-stones on the ROM with its own test save."""
        exe = Path(os.environ.get("FE8_NATIVE_EXE") or DEFAULT_NATIVE_EXE)
        if not dry_run and not exe.is_file():
            raise Unavailable(f"native engine not found: {exe} (build super-sacred-stones "
                              "or set FE8_NATIVE_EXE)")
        region = None if dry_run else native_region(exe)
        if region not in (None, "us"):
            raise Unavailable(f"{exe} is built for the {region.upper()} ROM and cannot run a US hack; "
                              "rebuild super-sacred-stones with -DFE8_REGION=us or set FE8_NATIVE_EXE")
        result = self.build(slug, base_rom, chapter, native=True)
        output = (self.path(slug) / "build").resolve()
        command = [str(exe), "--skip-intro", "--rom", str(output / ROM_NAME),
                   "--save", str(output / "native-test.sav")]
        # The patched ROM intentionally fails the port's clean-ROM SHA-1 check.
        env = {"FE8_DEV_SKIP_ROM_CHECK": "1"}
        pid = None
        if not dry_run:
            try:
                with open(output / "native.log", "wb") as log:
                    process = subprocess.Popen(command, cwd=exe.parent, env={**os.environ, **env},
                                               stdin=subprocess.DEVNULL, stdout=log,
                                               stderr=subprocess.STDOUT)
            except OSError as error:
                raise Unavailable(f"cannot launch {exe}: {error}")
            pid = process.pid
        return {"launched": not dry_run, "pid": pid, "command": command, "env": env, "build": result}

    # ---------- Catalog overlay ----------

    def catalog(self, slug, base):
        """Vanilla catalog with the project's overrides and additions layered on top."""
        with self.lock:
            directory = self.path(slug)
            result = {kind: [{**entry, "source": "base"} for entry in entries]
                      for kind, entries in base.items()}
            by_id = {item["id"]: item for item in result["items"]}
            for key, item in read_json(directory / "items.json", {}).get("items", {}).items():
                target = by_id.get(item.get("id"))
                if target is None:
                    result["items"].append({**item, "key": key, "source": "project"})
                    continue
                target["key"] = key
                if set(item) - {"id"}:  # more than a bare alias of the base item
                    target.update(item, source="override")
            char_overrides = self._characters_doc(directory)
            for ch in result.get("characters", []):
                ov = char_overrides.get(str(ch["id"]))
                if ov:
                    for key in ("name", "description", "defaultClass", "portraitId", "affinity", "baseLevel", "attributes"):
                        if key in ov:
                            ch[key] = ov[key]
                    if "baseStats" in ov:
                        ch["baseStats"] = {**ch.get("baseStats", {}), **ov["baseStats"]}
                    if "growths" in ov:
                        ch["growths"] = {**ch.get("growths", {}), **ov["growths"]}
                    if "weaponRanks" in ov:
                        ch["weaponRanks"] = list(ov["weaponRanks"])
                    ch["source"] = "project" if ov.get("isNew") else "override"
            class_overrides = self._classes_doc(directory)
            for cls in result.get("classes", []):
                ov = class_overrides.get(str(cls["id"]))
                if ov:
                    for key in ("name", "description", "promotion", "spriteId", "slowWalking", "defaultPortrait", "attributes"):
                        if key in ov:
                            cls[key] = ov[key]
                    for group in ("baseStats", "maxStats", "growths", "promoGains"):
                        if group in ov:
                            cls[group] = {**cls.get(group, {}), **ov[group]}
                    if "weaponRanks" in ov:
                        cls["weaponRanks"] = list(ov["weaponRanks"])
                    if "footprint" in ov:
                        cls["footprint"] = list(ov["footprint"])
                    cls["source"] = "override"
            units = read_json(directory / "units.json", {}).get("units", {})
            result["units"] = [{**unit, "key": key, "source": "project"} for key, unit in units.items()]
            base_maps = {m["id"]: m for m in result.get("maps", [])}
            for p in sorted((directory / "maps").glob("*.json")):
                if p.stem in base_maps:
                    base_maps[p.stem]["source"] = "override"
                else:
                    result["maps"].append({"id": p.stem, "source": "project"})
            result["chapters"] = [{"id": p.stem, "source": "project"}
                                  for p in sorted((directory / "chapters").glob("*.json"))]
            return result
