"""Custom portrait and standing map sprite management per project.

Mixed into projects.ProjectStore. Stores quantized PNGs under
projects/<slug>/portraits/ and projects/<slug>/sprites/ with metadata in
portraits.json and sprites.json.
"""
import base64
import binascii
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import fe8_gfx  # noqa: E402
import rom_assets  # noqa: E402
from storage import NotFound, ProjectError, read_json, require_object, write_json

PORTRAIT_MAX_ID = 510
SPRITE_MAX_ID = 127
MAX_PNG_BYTES = 2 * 1024 * 1024


def _decode_png_b64(value):
    if not isinstance(value, str) or not value.strip():
        raise ProjectError("pngBase64 is required")
    text = value.strip()
    if "," in text and text.lower().startswith("data:"):
        text = text.split(",", 1)[1]
    try:
        raw = base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        raise ProjectError("invalid base64 PNG data")
    if len(raw) > MAX_PNG_BYTES:
        raise ProjectError("PNG is too large (max 2 MiB)")
    return raw


def _clean_name(value, fallback):
    if value is None:
        return fallback
    if not isinstance(value, str):
        raise ProjectError("name must be a string")
    cleaned = value.strip()[:48]
    return cleaned or fallback


def _write_bytes(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_bytes(data)
    temp.replace(path)


def _vanilla_portrait_names():
    names = {}
    for ch in rom_assets.characters():
        pid = ch.get("portraitId")
        if pid and pid not in names and ch.get("name"):
            names[pid] = ch["name"]
    return names


def _vanilla_sprite_meta():
    rom = rom_assets.load()
    names = {}
    for cls in rom_assets.classes():
        sid = cls.get("spriteId")
        if sid is not None and sid not in names and cls.get("name"):
            names[sid] = cls["name"]
    sizes = {}
    for sid in rom_assets.sprite_ids():
        sizes[sid] = rom.u16(rom_assets.MAP_SPRITE_TABLE + 8 * sid + 2)
    return names, sizes


class AssetsMixin:
    @staticmethod
    def _portraits_doc(directory):
        doc = read_json(directory / "portraits.json", {"format": 1, "portraits": {}})
        portraits = doc.get("portraits")
        return portraits if isinstance(portraits, dict) else {}

    @staticmethod
    def _sprites_doc(directory):
        doc = read_json(directory / "sprites.json", {"format": 1, "sprites": {}})
        sprites = doc.get("sprites")
        return sprites if isinstance(sprites, dict) else {}

    def list_assets(self, slug):
        rom_assets.load()
        with self.lock:
            directory = self.path(slug)
            custom_p = self._portraits_doc(directory)
            custom_s = self._sprites_doc(directory)

        vanilla_p = set(rom_assets.portrait_ids())
        p_names = _vanilla_portrait_names()
        all_p_ids = sorted(vanilla_p | {int(k) for k in custom_p if str(k).isdigit()})
        portraits = []
        for pid in all_p_ids:
            key = str(pid)
            if key in custom_p:
                status = "edited" if pid in vanilla_p else "new"
                name = custom_p[key].get("name") or p_names.get(pid) or f"Portrait {pid}"
                has_mini = bool(custom_p[key].get("mini"))
            else:
                status = "vanilla"
                name = p_names.get(pid) or f"Portrait {pid}"
                has_mini = rom_assets.portrait_has_mini(pid)
            portraits.append({"id": pid, "name": name, "status": status, "hasMini": has_mini})

        vanilla_s = set(rom_assets.sprite_ids())
        s_names, s_sizes = _vanilla_sprite_meta()
        all_s_ids = sorted(vanilla_s | {int(k) for k in custom_s if str(k).isdigit()})
        sprites = []
        for sid in all_s_ids:
            key = str(sid)
            if key in custom_s:
                status = "edited" if sid in vanilla_s else "new"
                name = custom_s[key].get("name") or s_names.get(sid) or f"Sprite {sid}"
                size = custom_s[key].get("size", s_sizes.get(sid, 0))
            else:
                status = "vanilla"
                name = s_names.get(sid) or f"Sprite {sid}"
                size = s_sizes.get(sid, 0)
            sprites.append({"id": sid, "name": name, "size": size, "status": status})

        used_p = set(all_p_ids)
        next_p = next((i for i in rom_assets.encodable_new_portrait_ids() if i not in used_p), None)
        used_s = set(all_s_ids)
        next_s = next((i for i in range(max(vanilla_s, default=-1) + 1, SPRITE_MAX_ID + 1) if i not in used_s), None)
        return {
            "portraits": portraits,
            "sprites": sprites,
            "nextPortraitId": next_p,
            "nextSpriteId": next_s,
        }

    def import_portrait(self, slug, data):
        body = require_object(data)
        raw = _decode_png_b64(body.get("pngBase64"))
        try:
            packed = fe8_gfx.pack_portrait(raw)
        except fe8_gfx.GfxError as error:
            raise ProjectError(f"portrait PNG error: {error}")

        rom_assets.load()
        vanilla_p = set(rom_assets.portrait_ids())
        with self.lock:
            directory = self.path(slug)
            portraits = dict(self._portraits_doc(directory))
            req_id = body.get("id")
            if req_id is None:
                used = vanilla_p | {int(k) for k in portraits if str(k).isdigit()}
                pid = next((i for i in rom_assets.encodable_new_portrait_ids() if i not in used), None)
                if pid is None:
                    raise ProjectError("no free Huffman-encodable portrait IDs remaining")
            else:
                if type(req_id) is not int or not 1 <= req_id <= PORTRAIT_MAX_ID or (req_id & 0xFF) == 0:
                    raise ProjectError(f"portrait id must be 1..{PORTRAIT_MAX_ID} (and not 256)")
                pid = req_id

            name = _clean_name(body.get("name"), f"Portrait {pid}")
            mug_rel = f"portraits/p_{pid}.png"
            mini_rel = f"portraits/p_{pid}_mini.png"
            _write_bytes(directory / mug_rel, packed["mug_png"])
            _write_bytes(directory / mini_rel, packed["mini_png"])
            portraits[str(pid)] = {"name": name, "file": mug_rel, "mini": mini_rel}
            write_json(directory / "portraits.json", {"format": 1, "portraits": portraits})

            # Optionally register a speaker unit in units.json so RPGScript can use it immediately.
            speaker_key = None
            if body.get("registerSpeaker"):
                speaker_key = re.sub(r"[^a-z0-9_]+", "_", name.lower()).strip("_")
                if speaker_key:
                    units_doc = read_json(directory / "units.json", {"format": 1, "units": {}})
                    units = units_doc.setdefault("units", {})
                    if speaker_key not in units:
                        units[speaker_key] = {"character": 1, "class": 2, "level": 1, "portrait": pid}
                    else:
                        units[speaker_key]["portrait"] = pid
                    write_json(directory / "units.json", units_doc)

            self._touch(directory)
            status = "edited" if pid in vanilla_p else "new"
            return {"id": pid, "name": name, "status": status, "hasMini": True, "speaker": speaker_key}

    def delete_portrait(self, slug, portrait_id):
        with self.lock:
            directory = self.path(slug)
            portraits = dict(self._portraits_doc(directory))
            key = str(portrait_id)
            if key not in portraits:
                raise NotFound(f"no custom portrait {portrait_id}")
            entry = portraits.pop(key)
            for rel in (entry.get("file"), entry.get("mini")):
                if rel:
                    p = directory / rel
                    if p.is_file():
                        p.unlink()
            write_json(directory / "portraits.json", {"format": 1, "portraits": portraits})
            self._touch(directory)
            return {"deleted": portrait_id}

    def portrait_png(self, slug, portrait_id, mini=False):
        with self.lock:
            directory = self.path(slug)
            entry = self._portraits_doc(directory).get(str(portrait_id))
            if entry:
                rel = entry.get("mini") if mini else entry.get("file")
                path = directory / rel if rel else None
                if path and path.is_file():
                    return path.read_bytes()
                raise NotFound(f"custom portrait {portrait_id} file missing")
        return rom_assets.portrait_png(portrait_id, mini=mini)

    def import_sprite(self, slug, data):
        body = require_object(data)
        raw = _decode_png_b64(body.get("pngBase64"))
        req_size = body.get("size")
        if req_size is not None and req_size not in (0, 1, 2):
            raise ProjectError("sprite size must be 0 (16x16), 1 (16x32), or 2 (32x32)")
        player_pal = rom_assets.map_sprite_palette_bgr555("player")
        try:
            packed = fe8_gfx.pack_map_sprite(raw, size_code=req_size, palette_bgr555=player_pal)
        except fe8_gfx.GfxError as error:
            raise ProjectError(f"sprite PNG error: {error}")

        vanilla_s = set(rom_assets.sprite_ids())
        with self.lock:
            directory = self.path(slug)
            sprites = dict(self._sprites_doc(directory))
            req_id = body.get("id")
            if req_id is None:
                used = vanilla_s | {int(k) for k in sprites if str(k).isdigit()}
                sid = next((i for i in range(max(vanilla_s, default=-1) + 1, SPRITE_MAX_ID + 1)
                            if i not in used), None)
                if sid is None:
                    raise ProjectError("no free map sprite IDs remaining (max 127)")
            else:
                if type(req_id) is not int or not 0 <= req_id <= SPRITE_MAX_ID:
                    raise ProjectError(f"sprite id must be 0..{SPRITE_MAX_ID}")
                sid = req_id

            name = _clean_name(body.get("name"), f"Sprite {sid}")
            rel = f"sprites/s_{sid}.png"
            _write_bytes(directory / rel, packed["preview_png"])
            sprites[str(sid)] = {"name": name, "size": packed["size_code"], "file": rel}
            write_json(directory / "sprites.json", {"format": 1, "sprites": sprites})
            self._touch(directory)
            status = "edited" if sid in vanilla_s else "new"
            return {"id": sid, "name": name, "size": packed["size_code"], "status": status}

    def delete_sprite(self, slug, sprite_id):
        with self.lock:
            directory = self.path(slug)
            sprites = dict(self._sprites_doc(directory))
            key = str(sprite_id)
            if key not in sprites:
                raise NotFound(f"no custom sprite {sprite_id}")
            entry = sprites.pop(key)
            rel = entry.get("file")
            if rel and (directory / rel).is_file():
                (directory / rel).unlink()
            write_json(directory / "sprites.json", {"format": 1, "sprites": sprites})
            self._touch(directory)
            return {"deleted": sprite_id}

    def sprite_png(self, slug, sprite_id, faction="player"):
        if faction not in rom_assets.MAP_SPRITE_PALETTES:
            raise ProjectError(f"unknown faction {faction!r}")
        with self.lock:
            directory = self.path(slug)
            entry = self._sprites_doc(directory).get(str(sprite_id))
            if entry:
                rel = entry.get("file")
                path = directory / rel if rel else None
                if path and path.is_file():
                    png_bytes = path.read_bytes()
                    if faction == "player":
                        return png_bytes
                    return fe8_gfx.recolor_map_sprite_png(
                        png_bytes,
                        rom_assets.map_sprite_palette_bgr555("player"),
                        rom_assets.map_sprite_palette_bgr555(faction),
                    )
                raise NotFound(f"custom sprite {sprite_id} file missing")
        return rom_assets.map_sprite_png(sprite_id, faction=faction)
