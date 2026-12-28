"""Custom portrait and standing map sprite management per project.

Mixed into projects.ProjectStore. Stores quantized PNGs under
projects/<slug>/portraits/ and projects/<slug>/sprites/ with metadata in
portraits.json and sprites.json.
"""
import base64
import binascii
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import fe8_banim  # noqa: E402
import fe8_effects  # noqa: E402
import fe8_gfx  # noqa: E402
import rom_assets  # noqa: E402
from storage import NotFound, ProjectError, read_json, require_object, write_json

PORTRAIT_MAX_ID = 510
SPRITE_MAX_ID = 127
MAX_PNG_BYTES = 2 * 1024 * 1024
STUDIO_SETTINGS_PATH = ROOT / ".studio-settings.json"


def _read_studio_settings():
    data = read_json(STUDIO_SETTINGS_PATH, {})
    return data if isinstance(data, dict) else {}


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


def _find_aseprite():
    """Locate configured sprite editor, or auto-detect Aseprite/LibreSprite."""
    configured = _read_studio_settings().get("spriteEditor")
    if isinstance(configured, str) and configured.strip():
        cand = Path(configured.strip().strip('"'))
        if cand.is_file():
            return str(cand)
        found = shutil.which(configured.strip())
        if found:
            return found
    env_exe = os.environ.get("ASEPRITE_EXE")
    if env_exe and Path(env_exe).is_file():
        return env_exe
    for cmd in ("aseprite", "Aseprite", "libresprite"):
        found = shutil.which(cmd)
        if found:
            return found
    candidates = [
        Path(r"C:\Program Files (x86)\Steam\steamapps\common\Aseprite\Aseprite.exe"),
        Path(r"C:\Program Files\Aseprite\Aseprite.exe"),
        Path(r"C:\Program Files (x86)\Aseprite\Aseprite.exe"),
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Aseprite" / "Aseprite.exe",
    ]
    vdf = Path(r"C:\Program Files (x86)\Steam\steamapps\libraryfolders.vdf")
    if vdf.is_file():
        try:
            for match in re.finditer(r'"path"\s+"([^"]+)"', vdf.read_text(encoding="utf-8", errors="ignore")):
                lib = Path(match.group(1).replace("\\\\", "\\"))
                candidates.append(lib / "steamapps" / "common" / "Aseprite" / "Aseprite.exe")
        except OSError:
            pass
    for path in candidates:
        if path.is_file():
            return str(path)
    return None


def _open_file_in_aseprite(path):
    """Launch Aseprite on `path`, falling back to the OS default editor if Aseprite isn't installed."""
    exe = _find_aseprite()
    if exe:
        subprocess.Popen([exe, str(path)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return {"opened": True, "editor": Path(exe).name, "path": str(path)}
    if hasattr(os, "startfile"):
        os.startfile(str(path))
        return {"opened": True, "editor": "default", "path": str(path)}
    raise ProjectError("Aseprite not found; set ASEPRITE_EXE to its path")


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

    def export_portrait_sheet(self, slug, portrait_id):
        """Export portrait PNG (+ mini PNG + 16-color JASC .pal) into projects/<slug>/portraits/ for Aseprite."""
        if not (1 <= portrait_id <= PORTRAIT_MAX_ID) or (portrait_id & 0xFF) == 0:
            raise ProjectError(f"portrait id must be 1..{PORTRAIT_MAX_ID} (and not 256)")
        p_names = _vanilla_portrait_names()
        with self.lock:
            directory = self.path(slug)
            portraits = dict(self._portraits_doc(directory))
            key = str(portrait_id)
            existing = portraits.get(key, {})
            mug_rel = existing.get("file") or f"portraits/p_{portrait_id}.png"
            mini_rel = existing.get("mini") or f"portraits/p_{portrait_id}_mini.png"
            pal_rel = f"portraits/p_{portrait_id}.pal"
            mug_path = directory / mug_rel
            mini_path = directory / mini_rel
            if not mug_path.is_file():
                _write_bytes(mug_path, rom_assets.portrait_png(portrait_id, mini=False))
            if not mini_path.is_file() and rom_assets.portrait_has_mini(portrait_id):
                _write_bytes(mini_path, rom_assets.portrait_png(portrait_id, mini=True))
            # Write exact 16-color JASC-PAL palette alongside the PNG for Aseprite.
            packed = fe8_gfx.pack_portrait(
                mug_path.read_bytes(),
                mini_png_bytes=mini_path.read_bytes() if mini_path.is_file() else None,
            )
            pal_rgb = [fe8_gfx.bgr555_to_rgb(c) for c in packed["palette_bgr555"]]
            pal_txt = "\n".join(["JASC-PAL", "0100", "16", *(f"{r} {g} {b}" for r, g, b in pal_rgb)]) + "\n"
            _write_bytes(directory / pal_rel, pal_txt.encode("utf-8"))
            name = existing.get("name") or p_names.get(portrait_id) or f"Portrait {portrait_id}"
            entry = {"name": name, "file": mug_rel}
            if mini_path.is_file():
                entry["mini"] = mini_rel
            portraits[key] = entry
            write_json(directory / "portraits.json", {"format": 1, "portraits": portraits})
            self._touch(directory)
            return {
                "id": portrait_id,
                "file": mug_rel,
                "mini": mini_rel if mini_path.is_file() else None,
                "palette": pal_rel,
                "path": str(mug_path.resolve()),
            }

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
            _write_bytes(directory / rel, packed["sheet_png"])
            doc = read_json(directory / "sprites.json", {"format": 1, "sprites": {}})
            sprites[str(sid)] = {"name": name, "size": packed["size_code"], "file": rel}
            write_json(directory / "sprites.json", {**doc, "format": 1, "sprites": sprites})
            self._touch(directory)
            status = "edited" if sid in vanilla_s else "new"
            return {"id": sid, "name": name, "size": packed["size_code"], "status": status}

    def export_sprite_sheet(self, slug, sprite_id):
        """Export a 3-frame standing map sprite strip PNG into projects/<slug>/sprites/ for Aseprite editing."""
        if not (0 <= sprite_id <= SPRITE_MAX_ID):
            raise ProjectError(f"sprite id must be 0..{SPRITE_MAX_ID}")
        s_names, s_sizes = _vanilla_sprite_meta()
        with self.lock:
            directory = self.path(slug)
            doc = read_json(directory / "sprites.json", {"format": 1, "sprites": {}})
            sprites = dict(doc.get("sprites") or {})
            key = str(sprite_id)
            rel = sprites.get(key, {}).get("file") or f"sprites/s_{sprite_id}.png"
            target = directory / rel
            if not target.is_file():
                png = rom_assets.map_sprite_png(sprite_id, faction="player", strip=True)
                _write_bytes(target, png)
            size = sprites.get(key, {}).get("size", s_sizes.get(sprite_id, 0))
            name = sprites.get(key, {}).get("name") or s_names.get(sprite_id) or f"Sprite {sprite_id}"
            sprites[key] = {"name": name, "size": size, "file": rel}
            write_json(directory / "sprites.json", {**doc, "format": 1, "sprites": sprites})
            self._touch(directory)
            return {"id": sprite_id, "file": rel, "path": str(target.resolve())}

    def export_moving_sprite_sheet(self, slug, class_id):
        """Export a 15-frame moving map sprite strip (480x32 PNG) into projects/<slug>/sprites/ for Aseprite."""
        if not (1 <= class_id <= 127):
            raise ProjectError("class id must be 1..127")
        with self.lock:
            directory = self.path(slug)
            doc = read_json(directory / "sprites.json", {"format": 1, "sprites": {}})
            moving = dict(doc.get("moving") or {})
            key = str(class_id)
            rel = moving.get(key, {}).get("file") or f"sprites/m_{class_id}.png"
            target = directory / rel
            if not target.is_file():
                png = rom_assets.moving_map_sprite_strip_png(class_id, faction="player")
                _write_bytes(target, png)
            moving[key] = {"file": rel}
            write_json(directory / "sprites.json", {**doc, "format": 1, "moving": moving})
            self._touch(directory)
            return {"classId": class_id, "file": rel, "path": str(target.resolve())}

    def moving_sprite_png(self, slug, class_id, faction="player"):
        if faction not in rom_assets.MAP_SPRITE_PALETTES:
            raise ProjectError(f"unknown faction {faction!r}")
        with self.lock:
            directory = self.path(slug)
            doc = read_json(directory / "sprites.json", {"format": 1, "sprites": {}})
            entry = (doc.get("moving") or {}).get(str(class_id))
            if entry:
                path = directory / entry["file"]
                if path.is_file():
                    raw = path.read_bytes()
                    packed = fe8_gfx.pack_moving_map_sprite(
                        raw, rom_assets.map_sprite_palette_bgr555("player"))
                    strip = packed["strip_png"]
                    if faction == "player":
                        return strip
                    return fe8_gfx.recolor_map_sprite_png(
                        strip,
                        rom_assets.map_sprite_palette_bgr555("player"),
                        rom_assets.map_sprite_palette_bgr555(faction),
                    )
        return rom_assets.moving_map_sprite_strip_png(class_id, faction=faction)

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

    def get_studio_settings(self):
        with self.lock:
            saved = _read_studio_settings()
        return {
            "spriteEditor": saved.get("spriteEditor") or "",
            "detectedEditor": _find_aseprite() or "",
        }

    def put_studio_settings(self, data):
        body = require_object(data)
        editor = body.get("spriteEditor", "")
        if not isinstance(editor, str):
            raise ProjectError("spriteEditor must be a string")
        cleaned = editor.strip().strip('"')
        if cleaned and not (Path(cleaned).is_file() or shutil.which(cleaned)):
            raise ProjectError(f"editor executable not found: {cleaned}")
        with self.lock:
            saved = _read_studio_settings()
            if cleaned:
                saved["spriteEditor"] = cleaned
            else:
                saved.pop("spriteEditor", None)
            write_json(STUDIO_SETTINGS_PATH, saved)
        return self.get_studio_settings()

    # ---------- Battle animations (projects/<slug>/battle_anims/<id>/) ----------

    def _banim_dir(self, slug, anim_id):
        if not (1 <= anim_id <= fe8_banim.MAX_ID):
            raise ProjectError(f"battle animation id must be 1..{fe8_banim.MAX_ID}")
        return self.path(slug) / "battle_anims" / str(anim_id)

    def _banim_summary(self, slug, anim_id):
        directory = self._banim_dir(slug, anim_id)
        info = read_json(directory / "anim.json", None)
        if not isinstance(info, dict):
            raise NotFound(f"battle animation {anim_id} has not been exported")
        modes = {}
        for name, steps in (info.get("modes") or {}).items():
            frames = [s for s in steps if "frame" in s]
            modes[name] = {"frames": [{"frame": s["frame"], "duration": s.get("duration")} for s in frames],
                           "strikeFrame": fe8_banim.hit_frame(steps)}
        rel = f"battle_anims/{anim_id}"
        return {"id": anim_id, "name": info.get("name", ""), "sourceAnimId": info.get("sourceAnimId"),
                "file": f"{rel}/sheet.png", "path": str((directory / "sheet.png").resolve()),
                "modes": modes}

    def list_battle_anims(self, slug):
        with self.lock:
            ids = fe8_banim.anim_dirs(self.path(slug))
            return {"anims": [self._banim_summary(slug, i) for i in ids]}

    def get_battle_anim(self, slug, anim_id):
        with self.lock:
            return self._banim_summary(slug, anim_id)

    def export_battle_anim(self, slug, anim_id, data=None, source_id=None):
        """Export a vanilla animation for editing. Existing edits are kept unless overwrite."""
        overwrite = require_object(data or {}).get("overwrite") is True
        with self.lock:
            directory = self._banim_dir(slug, anim_id)
            exists = (directory / "anim.json").is_file()
            if not exists or overwrite:
                if source_id is None:
                    info = read_json(directory / "anim.json", {}) if exists else {}
                    source_id = info.get("sourceAnimId", anim_id)
                try:
                    fe8_banim.export_anim(rom_assets.load().data, source_id, directory, anim_id)
                except fe8_banim.BanimError as error:
                    raise ProjectError(str(error))
                self._touch(self.path(slug))
            return self._banim_summary(slug, anim_id)

    def new_battle_anim(self, slug, data):
        """Create the next free battle animation id as a copy of a vanilla one."""
        source = require_object(data).get("sourceAnimId")
        if type(source) is not int or not 1 <= source <= fe8_banim.VANILLA_COUNT:
            raise ProjectError(f"sourceAnimId must be 1..{fe8_banim.VANILLA_COUNT}")
        with self.lock:
            used = fe8_banim.anim_dirs(self.path(slug))
            anim_id = fe8_banim.VANILLA_COUNT + 1
            while anim_id in used:
                anim_id += 1
            return self.export_battle_anim(slug, anim_id, {"overwrite": True}, source_id=source)

    def put_battle_anim(self, slug, anim_id, data):
        """Edit timing: {mode, frames?: [{frame, duration}], strikeFrame?: n}."""
        require_object(data)
        with self.lock:
            directory = self._banim_dir(slug, anim_id)
            info = read_json(directory / "anim.json", None)
            if not isinstance(info, dict):
                raise NotFound(f"battle animation {anim_id} has not been exported")
            mode = data.get("mode")
            if mode not in fe8_banim.MODE_NAMES:
                raise ProjectError(f"mode must be one of {', '.join(fe8_banim.MODE_NAMES)}")
            try:
                if "frames" in data:
                    fe8_banim.set_frames(info, mode, data["frames"])
                if "strikeFrame" in data:
                    fe8_banim.set_strike(info, mode, data["strikeFrame"])
                    # The layer drawn behind the attacker must pause on the same frame.
                    back = f"{mode}_back"
                    if back in info["modes"] and fe8_banim.hit_frame(info["modes"][back]) is not None:
                        fe8_banim.set_strike(info, back, data["strikeFrame"])
            except fe8_banim.BanimError as error:
                raise ProjectError(str(error))
            previous = (directory / "anim.json").read_bytes()
            fe8_banim.save_info(directory, info)
            try:
                fe8_banim.load_anim(directory)
            except fe8_banim.BanimError as error:
                (directory / "anim.json").write_bytes(previous)
                raise ProjectError(str(error))
            self._touch(self.path(slug))
            return self._banim_summary(slug, anim_id)

    def delete_battle_anim(self, slug, anim_id):
        with self.lock:
            directory = self._banim_dir(slug, anim_id)
            if not directory.is_dir():
                raise NotFound(f"battle animation {anim_id} has not been exported")
            if anim_id > fe8_banim.VANILLA_COUNT:
                classes = read_json(self.path(slug) / "classes.json", {}).get("classes", {})
                users = [k for k, v in classes.items() if anim_id in v.get("battleAnims", {}).values()]
                if users:
                    raise ProjectError(f"battle animation {anim_id} is assigned to class {', '.join(users)}")
            shutil.rmtree(directory)
            self._touch(self.path(slug))
            return {"deleted": anim_id}

    def battle_anim_frames(self, slug, anim_id, faction="player", mode=0):
        """Live preview: the project's edited animation, else the vanilla one."""
        with self.lock:
            directory = self._banim_dir(slug, anim_id)
            if not (directory / "anim.json").is_file():
                return rom_assets.battle_anim_frames(anim_id, faction, mode)
            try:
                result = fe8_banim.preview(directory, faction, mode)
            except (fe8_banim.BanimError, OSError) as error:
                raise ProjectError(str(error))
        result["images"] = ["data:image/png;base64," + base64.b64encode(p).decode("ascii")
                            for p in result["images"]]
        result["custom"] = True
        return result

    # ---------- Spell and map effects (projects/<slug>/effects/<id>/) ----------

    def _effect_dir(self, slug, effect_id):
        if not fe8_effects.ID_PATTERN.fullmatch(effect_id):
            raise ProjectError("effect id must be 1..32 lower-case letters, digits, '-' or '_'")
        return self.path(slug) / "effects" / effect_id

    def _effect_info(self, directory, effect_id):
        if not (directory / "effect.json").is_file():
            raise NotFound(f"effect {effect_id!r} has not been exported")
        try:
            return fe8_effects.load_info(directory)
        except fe8_effects.EffectError as error:
            raise ProjectError(str(error))

    def _effect_summary(self, slug, effect_id):
        """effect.json plus paths; "error" says why the current files would not build."""
        directory = self._effect_dir(slug, effect_id)
        summary = {"id": effect_id, "file": f"effects/{effect_id}/sheet.png",
                   "path": str((directory / "sheet.png").resolve()), "error": None,
                   "name": effect_id, "template": None, "target": None, "frameCount": 0,
                   "hitFrame": None, "sequences": {}, "variants": []}
        try:
            info = self._effect_info(directory, effect_id)
            # Hand edits may be missing or mistyped: keep the safe default for those.
            for key, kind in (("name", str), ("template", str), ("target", str), ("frameCount", int),
                              ("hitFrame", int), ("hitDelay", int)):
                if type(info.get(key)) is kind:
                    summary[key] = info[key]
            blend, sfx, sequences = info.get("blend"), info.get("sfx"), info.get("sequences")
            if isinstance(blend, dict):
                summary["blend"] = blend
            if isinstance(sfx, dict):
                summary["sfx"] = sfx
            if isinstance(sequences, dict):
                summary["sequences"] = {
                    name: steps for name, steps in sequences.items()
                    if isinstance(steps, list) and all(isinstance(step, dict) for step in steps)}
            summary["variants"] = list(fe8_effects.TEMPLATES[info["template"]]["variants"])
            fe8_effects.compile_effect(fe8_effects.load_effect(directory))
        except (ProjectError, fe8_effects.EffectError) as error:
            summary["error"] = str(error)
        return summary

    def list_effects(self, slug):
        with self.lock:
            ids = fe8_effects.effect_dirs(self.path(slug))
            return {"effects": [self._effect_summary(slug, i) for i in ids],
                    "templates": [{"id": key, "name": spec["name"], "kind": spec["kind"]}
                                  for key, spec in fe8_effects.TEMPLATES.items()]}

    def get_effect(self, slug, effect_id):
        with self.lock:
            self._effect_info(self._effect_dir(slug, effect_id), effect_id)
            return self._effect_summary(slug, effect_id)

    def _write_effect(self, slug, effect_id, template, target, name=None):
        try:
            fe8_effects.export_effect(rom_assets.load().data, template,
                                      self._effect_dir(slug, effect_id), name=name, target=target)
        except (fe8_effects.EffectError, fe8_banim.BanimError) as error:
            raise ProjectError(str(error))
        self._touch(self.path(slug))

    def _effect_targets(self, slug, skip):
        """(directory, effect.json) of the other effects; unreadable ones are left to their own error."""
        for other, directory in fe8_effects.effect_dirs(self.path(slug)).items():
            if other == skip:
                continue
            try:
                info = read_json(directory / "effect.json", None)
            except (ProjectError, OSError, ValueError):
                continue
            if isinstance(info, dict):
                yield directory, info

    def _clear_target(self, slug, target, keep):
        """Only one effect may replace a vanilla effect."""
        for directory, info in self._effect_targets(slug, keep):
            if info.get("target") == target:
                info["target"] = None
                fe8_effects.save_info(directory, info)

    def export_effect(self, slug, effect_id, data=None):
        """Export a vanilla effect under its template id. Existing edits are kept unless overwrite."""
        overwrite = require_object(data or {}).get("overwrite") is True
        with self.lock:
            directory = self._effect_dir(slug, effect_id)
            exists = (directory / "effect.json").is_file()
            if not exists or overwrite:
                info = self._effect_info(directory, effect_id) if exists else None
                template = info["template"] if info else effect_id
                if template not in fe8_effects.TEMPLATES:
                    raise ProjectError(f"no vanilla effect {effect_id!r}")
                taken = any(other.get("target") == template
                            for _, other in self._effect_targets(slug, effect_id))
                target = info.get("target") if info else None if taken else template
                self._write_effect(slug, effect_id, template, target, info and info.get("name"))
            return self._effect_summary(slug, effect_id)

    def new_effect(self, slug, data):
        """Create a custom effect from a template. It is a draft until given a target."""
        body = require_object(data)
        effect_id, template = body.get("id"), body.get("template")
        if template not in fe8_effects.TEMPLATES:
            raise ProjectError(f"template must be one of {', '.join(fe8_effects.TEMPLATES)}")
        if not isinstance(effect_id, str) or effect_id in fe8_effects.TEMPLATES:
            raise ProjectError("id is required and must differ from the template names")
        with self.lock:
            directory = self._effect_dir(slug, effect_id)
            if directory.exists():
                raise ProjectError(f"effect {effect_id!r} already exists")
            self._write_effect(slug, effect_id, template, None, _clean_name(body.get("name"), effect_id))
            return self._effect_summary(slug, effect_id)

    def put_effect(self, slug, effect_id, data):
        """Edit effect.json: any of target, name, sequences, hitFrame, hitDelay, blend, sfx."""
        require_object(data)
        keys = ("target", "name", "sequences", "hitFrame", "hitDelay", "blend", "sfx")
        unknown = sorted(set(data) - set(keys))
        if unknown:
            raise ProjectError(f"unknown effect field {unknown[0]!r}")
        with self.lock:
            directory = self._effect_dir(slug, effect_id)
            info = self._effect_info(directory, effect_id)
            info.update(data)
            previous = (directory / "effect.json").read_bytes()
            fe8_effects.save_info(directory, info)
            try:
                fe8_effects.load_effect(directory)
            except fe8_effects.EffectError as error:
                (directory / "effect.json").write_bytes(previous)
                raise ProjectError(str(error))
            if data.get("target"):
                self._clear_target(slug, data["target"], effect_id)
            self._touch(self.path(slug))
            return self._effect_summary(slug, effect_id)

    def delete_effect(self, slug, effect_id):
        with self.lock:
            directory = self._effect_dir(slug, effect_id)
            if not directory.is_dir():
                raise NotFound(f"effect {effect_id!r} has not been exported")
            shutil.rmtree(directory)
            self._touch(self.path(slug))
            return {"deleted": effect_id}

    def effect_frames(self, slug, effect_id, sequence=None, variant=None):
        with self.lock:
            directory = self._effect_dir(slug, effect_id)
            self._effect_info(directory, effect_id)
            try:
                result = fe8_effects.preview(directory, sequence, variant)
            except fe8_effects.EffectError as error:
                raise ProjectError(str(error))
        result["images"] = ["data:image/png;base64," + base64.b64encode(p).decode("ascii")
                            for p in result["images"]]
        return result

    def open_asset_file(self, slug, data):
        """Open an exported project asset PNG in Aseprite (or default image editor)."""
        rel = require_object(data).get("file")
        if not isinstance(rel, str) or not rel.strip():
            raise ProjectError("file is required")
        with self.lock:
            directory = self.path(slug).resolve()
            target = (directory / rel).resolve()
            if directory not in target.parents or not target.is_file():
                raise NotFound(f"asset file {rel!r} not found")
        return _open_file_in_aseprite(target)

    def sprite_png(self, slug, sprite_id, faction="player", frame=0, strip=False):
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
                    if not strip:
                        png_bytes = fe8_gfx.crop_sprite_frame_png(png_bytes, frame)
                    if faction == "player":
                        return png_bytes
                    return fe8_gfx.recolor_map_sprite_png(
                        png_bytes,
                        rom_assets.map_sprite_palette_bgr555("player"),
                        rom_assets.map_sprite_palette_bgr555(faction),
                    )
                raise NotFound(f"custom sprite {sprite_id} file missing")
        return rom_assets.map_sprite_png(sprite_id, faction=faction, frame=frame, strip=strip)
