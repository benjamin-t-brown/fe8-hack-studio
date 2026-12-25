"""Multi-project storage: each projects/<slug>/ is an overlay over the vanilla FE8 catalog."""
import json
import os
import re
import shutil
import struct
import sys
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "server"))
import build_rom  # noqa: E402
import rom_assets  # noqa: E402

STARTER_DIR = ROOT / "project"

TEMPLATES = ("vanilla", "starter")
FOLDER_KINDS = ("maps", "scripts", "items", "units", "portraits", "sprites")
DEFAULT_STATE = {"activeApp": "projects", "chapter": None, "map": None, "floor": 0,
                 "zoom": 1, "pan": {"x": 0, "y": 0}, "tool": "brush"}
ID_PATTERN = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(10)), *(f"lpt{i}" for i in range(10))}


class ProjectError(Exception):
    status = 400


class NotFound(ProjectError):
    status = 404


def check_id(value):
    if not ID_PATTERN.fullmatch(value) or value in RESERVED:
        raise ProjectError(f"invalid id {value!r} (use a-z, 0-9, - and _)")
    return value


def now():
    return datetime.now(timezone.utc).isoformat()


def read_json(path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        if default is not None:
            return default
        raise NotFound(f"{path.name} not found")
    except ValueError as error:
        raise ProjectError(f"{path.name} is not valid JSON: {error}")


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
        json.dump(data, stream, indent=2)
        stream.write("\n")
    os.replace(temp, path)


def require_object(data):
    if not isinstance(data, dict):
        raise ProjectError("expected a JSON object")
    return data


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


class ProjectStore:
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

    # ---------- Build ----------

    def build(self, slug, base_rom):
        """Compile the project into projects/<slug>/build/ with tools/build_rom.py."""
        with self.lock:
            directory = self.path(slug)
            try:
                hooks, patch_size = build_rom.build(base_rom, directory, directory / "build")
            except build_rom.BuildError as error:
                raise ProjectError(str(error))
            except (KeyError, TypeError, ValueError, struct.error) as error:
                raise ProjectError(f"invalid project data: {type(error).__name__}: {error}")
            return {"chapters": sorted(hooks["chapters"]), "patchSize": patch_size,
                    "romSha1": hooks["rom_sha1"]}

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
