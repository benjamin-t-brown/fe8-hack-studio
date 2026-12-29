"""Custom portrait and standing map sprite management per project.

Mixed into projects.ProjectStore. Stores quantized PNGs under
projects/<slug>/portraits/, projects/<slug>/sprites/ and projects/<slug>/assets/icons/
with metadata in portraits.json, sprites.json and icons.json.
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
import fe8_tileanim  # noqa: E402
import fe8_tileset  # noqa: E402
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


def _detect_aseprite():
    """Auto-detect Aseprite or LibreSprite on PATH or common install locations."""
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


def _detect_paintdotnet():
    """Auto-detect Paint.NET on PATH or common Windows install locations."""
    env_exe = os.environ.get("PAINTDOTNET_EXE")
    if env_exe and Path(env_exe).is_file():
        return env_exe
    for cmd in ("paintdotnet", "PaintDotNet"):
        found = shutil.which(cmd)
        if found:
            return found
    local = Path(os.environ.get("LOCALAPPDATA", ""))
    candidates = [
        Path(r"C:\Program Files\paint.net\paintdotnet.exe"),
        Path(r"C:\Program Files\Paint.NET\PaintDotNet.exe"),
        local / "Microsoft" / "WindowsApps" / "paintdotnet.exe",
        local / "Programs" / "paint.net" / "paintdotnet.exe",
    ]
    for path in candidates:
        if path.is_file():
            return str(path)
    return None


def _resolve_exe(value):
    if isinstance(value, str) and value.strip():
        cand = Path(value.strip().strip('"'))
        if cand.is_file():
            return str(cand)
        found = shutil.which(value.strip())
        if found:
            return found
    return None


def _find_aseprite():
    """Locate configured Aseprite/LibreSprite, or auto-detect it."""
    saved = _read_studio_settings()
    for key in ("asepriteExe", "spriteEditor"):
        val = saved.get(key)
        if key == "spriteEditor" and isinstance(val, str) and "paintdotnet" in val.lower():
            continue
        found = _resolve_exe(val)
        if found:
            return found
    return _detect_aseprite()


def _find_paintdotnet():
    """Locate configured Paint.NET, or auto-detect it."""
    saved = _read_studio_settings()
    for key in ("paintDotNetExe", "spriteEditor"):
        val = saved.get(key)
        if key == "spriteEditor" and not (isinstance(val, str) and "paintdotnet" in val.lower()):
            continue
        found = _resolve_exe(val)
        if found:
            return found
    return _detect_paintdotnet()


def _extract_asset_palette_rgb(path):
    """Return [(r, g, b), ...] from an indexed PNG's PLTE chunk or sibling anim/tile JSON."""
    path = Path(path)
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    if raw[:8] == b"\x89PNG\r\n\x1a\n":
        pos = 8
        while pos + 12 <= len(raw):
            length = int.from_bytes(raw[pos:pos + 4], "big")
            ctype = raw[pos + 4:pos + 8]
            data = raw[pos + 8:pos + 8 + length]
            pos += 12 + length
            if ctype == b"PLTE" and length >= 3:
                count = min(length // 3, 96)
                return [(data[i * 3], data[i * 3 + 1], data[i * 3 + 2]) for i in range(count)]
            if ctype == b"IEND":
                break
    # Fallback if the user already re-saved the PNG as 32-bit RGBA in Paint.NET.
    for meta_name, key in (("anim.json", "palette"), ("tileanim.json", "colors"), ("tileset.json", "colors")):
        meta = read_json(path.parent / meta_name, None)
        if isinstance(meta, dict) and isinstance(meta.get(key), list) and len(meta[key]) >= 16:
            return [fe8_gfx.bgr555_to_rgb(int(c)) for c in meta[key][:16]]
    return None


def _sync_paintdotnet_palette(path):
    """Write the asset's palette as `fe8-current.txt` in Paint.NET's Palettes folder."""
    colors = _extract_asset_palette_rgb(path)
    if not colors:
        return None
    target = _paintdotnet_palettes_dir()
    lines = [
        "; paint.net Palette File",
        f"; FE8 Active Asset ({Path(path).name}) - Index 0 is transparent in FE8",
        *(f"FF{r:02X}{g:02X}{b:02X}" for r, g, b in colors),
    ]
    try:
        _write_bytes(target / "fe8-current.txt", ("\n".join(lines) + "\n").encode("ascii"))
    except OSError:
        return None
    return "fe8-current"


def _open_file_in_aseprite(path, editor=None):
    """Launch the requested sprite editor (`aseprite`, `paintdotnet`, or default) on `path`."""
    if editor == "aseprite":
        exe = _find_aseprite()
        if not exe:
            raise ProjectError("Aseprite not found; configure Aseprite in Studio Settings")
    elif editor == "paintdotnet":
        exe = _find_paintdotnet()
        if not exe:
            raise ProjectError("Paint.NET not found; configure Paint.NET in Studio Settings")
    else:
        exe = _find_aseprite() or _find_paintdotnet()
    palette_name = None
    if exe and (editor == "paintdotnet" or "paintdotnet" in Path(exe).name.lower()):
        palette_name = _sync_paintdotnet_palette(path)
    if exe:
        subprocess.Popen([exe, str(path)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        result = {"opened": True, "editor": Path(exe).name, "path": str(path)}
        if palette_name:
            result["palette"] = palette_name
        return result
    if hasattr(os, "startfile"):
        os.startfile(str(path))
        return {"opened": True, "editor": "default", "path": str(path)}
    raise ProjectError("No sprite editor found; configure Aseprite or Paint.NET in Studio Settings")


def _aseprite_palettes_dir():
    """Aseprite's user palette folder; ASEPRITE_PALETTES_DIR overrides it (tests)."""
    override = os.environ.get("ASEPRITE_PALETTES_DIR")
    if override:
        return Path(override)
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
        return base / "Aseprite" / "palettes"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Aseprite" / "palettes"
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "aseprite" / "palettes"


def _paintdotnet_palettes_dir():
    """Paint.NET's user palette folder; PAINTDOTNET_PALETTES_DIR overrides it (tests)."""
    override = os.environ.get("PAINTDOTNET_PALETTES_DIR")
    if override:
        return Path(override)
    docs = Path.home() / "Documents"
    if sys.platform == "win32":
        try:
            import ctypes
            buf = ctypes.create_unicode_buffer(260)
            if ctypes.windll.shell32.SHGetFolderPathW(0, 5, 0, 0, buf) == 0 and buf.value:
                docs = Path(buf.value)
        except Exception:
            pass
    return docs / "paint.net User Files" / "Palettes"


def _map_palettes():
    """Player palette and the other unit palettes, for index-preserving sprite packing."""
    rom = rom_assets.load()
    player, *others = [[rom.u16(offset + 2 * i) for i in range(16)]
                       for offset in fe8_gfx.MAP_PALETTE_OFFSETS.values()]
    return player, others


def _pack_standing(raw, size_code):
    player, others = _map_palettes()
    try:
        return fe8_gfx.pack_map_sprite(raw, size_code=size_code, palette_bgr555=player, alt_palettes=others)
    except fe8_gfx.GfxError as error:
        raise ProjectError(f"sprite PNG error: {error}")


def _pack_moving(raw):
    player, others = _map_palettes()
    try:
        return fe8_gfx.pack_moving_map_sprite(raw, player, alt_palettes=others)
    except fe8_gfx.GfxError as error:
        raise ProjectError(f"moving sprite PNG error: {error}")


def _pack_portrait(raw, mini=None):
    try:
        return fe8_gfx.pack_portrait(raw, mini_png_bytes=mini)
    except fe8_gfx.GfxError as error:
        raise ProjectError(f"portrait PNG error: {error}")


def _vanilla_portrait_indexed(portrait_id, mini):
    """A ROM portrait as an indexed PNG that keeps the ROM's palette order."""
    rom = rom_assets.load()
    entry = rom_assets.PORTRAIT_TABLE + (portrait_id - 1) * rom_assets.PORTRAIT_SIZE
    raw = rom_assets.portrait_png(portrait_id, mini=mini)
    offset = rom.pointer(entry + 8)
    palette = [rom.u16(offset + 2 * i) for i in range(16)]
    width, height, rgba = fe8_gfx.decode_png(raw)
    indices = fe8_gfx.quantize_16(rgba, width, height, fixed_palette_bgr555=palette)[0]
    return fe8_gfx.encode_indexed_png(width, height, indices, palette)


def _portrait_files(directory, portraits, portrait_id):
    """(mug PNG, mini PNG or None) as currently used by the project, else from the ROM."""
    entry = portraits.get(str(portrait_id))
    if entry:
        mug = directory / entry["file"]
        if not mug.is_file():
            raise NotFound(f"custom portrait {portrait_id} file missing")
        mini = directory / entry["mini"] if entry.get("mini") else None
        return mug.read_bytes(), mini.read_bytes() if mini and mini.is_file() else None
    if portrait_id not in rom_assets.portrait_ids():
        raise NotFound(f"no portrait {portrait_id}")
    mini = _vanilla_portrait_indexed(portrait_id, True) if rom_assets.portrait_has_mini(portrait_id) else None
    return _vanilla_portrait_indexed(portrait_id, False), mini


def _pal_text(palette_bgr555):
    rgb = [fe8_gfx.bgr555_to_rgb(c) for c in palette_bgr555]
    return ("\n".join(["JASC-PAL", "0100", "16", *(f"{r} {g} {b}" for r, g, b in rgb)]) + "\n").encode("utf-8")


def _item_icon_palette():
    rom = rom_assets.load()
    return [rom.u16(fe8_gfx.ITEM_ICON_PALETTE + 2 * i) for i in range(16)]


def _pack_icon(raw):
    try:
        return fe8_gfx.pack_item_icon(raw, _item_icon_palette())
    except fe8_gfx.GfxError as error:
        raise ProjectError(f"item icon PNG error: {error}")


def _vanilla_icon_png(icon_id):
    offset = fe8_gfx.ITEM_ICON_TILES + icon_id * fe8_gfx.ITEM_ICON_SIZE
    tiles = rom_assets.load().data[offset:offset + fe8_gfx.ITEM_ICON_SIZE]
    return fe8_gfx.item_icon_tiles_to_png(tiles, _item_icon_palette())


def _vanilla_icon_names():
    names = {}
    for item in rom_assets.items():
        if item.get("name"):
            names.setdefault(item["iconId"], item["name"])
    return names


def _check_icon_id(icon_id):
    if type(icon_id) is not int or not 0 <= icon_id <= fe8_gfx.ITEM_ICON_MAX_ID:
        raise ProjectError(f"icon id must be 0..{fe8_gfx.ITEM_ICON_MAX_ID}")


def _next_icon_id(icons):
    return next((i for i in range(fe8_gfx.VANILLA_ITEM_ICONS, fe8_gfx.ITEM_ICON_MAX_ID + 1)
                 if str(i) not in icons), None)


def _class_id(body):
    value = body.get("classId")
    if value is not None and (type(value) is not int or not 1 <= value <= 127):
        raise ProjectError("classId must be 1..127")
    return value


def _png_url(data):
    return "data:image/png;base64," + base64.b64encode(data).decode("ascii")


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

    # ---------- 16x16 item icons (projects/<slug>/assets/icons/) ----------

    @staticmethod
    def _icons_doc(directory):
        doc = read_json(directory / "icons.json", {"format": 1, "icons": {}})
        icons = doc.get("icons")
        return icons if isinstance(icons, dict) else {}

    def _save_icon(self, directory, icons, icon_id, name, png):
        """Write assets/icons/i_<id>.png (unless png is None) and register it in icons.json."""
        rel = f"assets/icons/i_{icon_id}.png"
        if png is not None:
            _write_bytes(directory / rel, png)
        icons[str(icon_id)] = {"name": name, "file": rel}
        write_json(directory / "icons.json", {"format": 1, "icons": icons})
        self._touch(directory)
        status = "edited" if icon_id < fe8_gfx.VANILLA_ITEM_ICONS else "new"
        return {"id": icon_id, "name": name, "status": status, "file": rel,
                "path": str((directory / rel).resolve())}

    def _icon_source(self, directory, icons, icon_id):
        """The icon PNG in use: the project's, else the ROM's."""
        entry = icons.get(str(icon_id))
        if entry:
            path = directory / entry["file"]
            if not path.is_file():
                raise NotFound(f"custom item icon {icon_id} file missing")
            return path.read_bytes()
        if not 0 <= icon_id < fe8_gfx.VANILLA_ITEM_ICONS:
            raise NotFound(f"no item icon {icon_id}")
        return _vanilla_icon_png(icon_id)

    def list_icons(self, slug):
        names = _vanilla_icon_names()
        with self.lock:
            custom = self._icons_doc(self.path(slug))
        ids = set(range(fe8_gfx.VANILLA_ITEM_ICONS)) | {int(k) for k in custom if str(k).isdigit()}
        icons = []
        for icon_id in sorted(ids):
            entry = custom.get(str(icon_id))
            status = "vanilla" if not entry else "edited" if icon_id < fe8_gfx.VANILLA_ITEM_ICONS else "new"
            name = (entry or {}).get("name") or names.get(icon_id) or f"Icon {icon_id}"
            icons.append({"id": icon_id, "name": name, "status": status})
        return {"icons": icons, "nextIconId": _next_icon_id(custom)}

    def export_icon(self, slug, icon_id):
        """Make sure the icon exists as an indexed PNG in the project for Aseprite."""
        _check_icon_id(icon_id)
        names = _vanilla_icon_names()
        with self.lock:
            directory = self.path(slug)
            icons = dict(self._icons_doc(directory))
            raw = self._icon_source(directory, icons, icon_id)
            entry = icons.get(str(icon_id), {})
            name = entry.get("name") or names.get(icon_id) or f"Icon {icon_id}"
            # Leave the artist's indexed edits alone.
            keep = entry.get("file") == f"assets/icons/i_{icon_id}.png" and fe8_gfx.is_indexed_png(raw)
            return self._save_icon(directory, icons, icon_id, name, None if keep else _pack_icon(raw)["png"])

    def clone_icon(self, slug, icon_id, data=None):
        """Copy a vanilla or custom icon to the next new icon ID."""
        body = require_object(data or {})
        _check_icon_id(icon_id)
        names = _vanilla_icon_names()
        with self.lock:
            directory = self.path(slug)
            icons = dict(self._icons_doc(directory))
            png = _pack_icon(self._icon_source(directory, icons, icon_id))["png"]
            new_id = _next_icon_id(icons)
            if new_id is None:
                raise ProjectError(f"no free item icon IDs remaining (max {fe8_gfx.ITEM_ICON_MAX_ID})")
            source = icons.get(str(icon_id), {}).get("name") or names.get(icon_id) or f"Icon {icon_id}"
            name = _clean_name(body.get("name"), f"{source} Copy"[:48])
            return self._save_icon(directory, icons, new_id, name, png)

    def import_icon(self, slug, data):
        """Store a PNG (quantized to the item icon palette) as a given or the next new icon."""
        body = require_object(data)
        png = _pack_icon(_decode_png_b64(body.get("pngBase64")))["png"]
        names = _vanilla_icon_names()
        with self.lock:
            directory = self.path(slug)
            icons = dict(self._icons_doc(directory))
            icon_id = body.get("id")
            if icon_id is None:
                icon_id = _next_icon_id(icons)
                if icon_id is None:
                    raise ProjectError(f"no free item icon IDs remaining (max {fe8_gfx.ITEM_ICON_MAX_ID})")
            _check_icon_id(icon_id)
            previous = icons.get(str(icon_id), {}).get("name") or names.get(icon_id) or f"Icon {icon_id}"
            return self._save_icon(directory, icons, icon_id, _clean_name(body.get("name"), previous), png)

    def delete_icon(self, slug, icon_id):
        """Delete a new icon, or reset a vanilla one."""
        with self.lock:
            directory = self.path(slug)
            icons = dict(self._icons_doc(directory))
            entry = icons.pop(str(icon_id), None)
            if entry is None:
                raise NotFound(f"no custom item icon {icon_id}")
            path = directory / entry["file"]
            if path.is_file():
                path.unlink()
            write_json(directory / "icons.json", {"format": 1, "icons": icons})
            self._touch(directory)
            return {"deleted": icon_id}

    def icon_png(self, slug, icon_id):
        """The icon as the game will draw it."""
        _check_icon_id(icon_id)
        with self.lock:
            directory = self.path(slug)
            raw = self._icon_source(directory, self._icons_doc(directory), icon_id)
        return _pack_icon(raw)["png"]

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
        users = self._sprite_classes(directory)
        with self.lock:
            class_moving = read_json(directory / "sprites.json", {}).get("moving") or {}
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
            class_ids = users.get(sid, [])
            own_moving = bool(custom_s.get(key, {}).get("moving"))
            moving_edited = own_moving or any(str(c) in class_moving for c in class_ids)
            sprites.append({"id": sid, "name": name, "size": size, "status": status, "classIds": class_ids,
                            "hasMoving": own_moving or bool(class_ids), "movingEdited": moving_edited})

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
        packed = _pack_portrait(raw)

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

    @staticmethod
    def _check_portrait_id(portrait_id):
        if not (1 <= portrait_id <= PORTRAIT_MAX_ID) or (portrait_id & 0xFF) == 0:
            raise ProjectError(f"portrait id must be 1..{PORTRAIT_MAX_ID} (and not 256)")

    def export_portrait_sheet(self, slug, portrait_id):
        """Export indexed mug + mini PNGs (+ 16-color JASC .pal) into projects/<slug>/portraits/ for Aseprite."""
        self._check_portrait_id(portrait_id)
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
            mug, mini = _portrait_files(directory, portraits, portrait_id)
            packed = _pack_portrait(mug, mini)
            # Write new files, and upgrade older RGBA ones; leave the artist's indexed edits alone.
            if (not mug_path.is_file() or not mini_path.is_file()
                    or not fe8_gfx.is_indexed_png(mug) or not fe8_gfx.is_indexed_png(mini or b"")):
                _write_bytes(mug_path, packed["mug_png"])
                _write_bytes(mini_path, packed["mini_png"])
            _write_bytes(directory / pal_rel, _pal_text(packed["palette_bgr555"]))
            name = existing.get("name") or p_names.get(portrait_id) or f"Portrait {portrait_id}"
            portraits[key] = {"name": name, "file": mug_rel, "mini": mini_rel}
            write_json(directory / "portraits.json", {"format": 1, "portraits": portraits})
            self._touch(directory)
            return {
                "id": portrait_id,
                "file": mug_rel,
                "mini": mini_rel,
                "palette": pal_rel,
                "path": str(mug_path.resolve()),
            }

    def clone_portrait(self, slug, portrait_id, data=None):
        """Copy a vanilla or custom portrait (mug + mini) to a new ID as editable indexed PNGs."""
        body = require_object(data or {})
        self._check_portrait_id(portrait_id)
        rom_assets.load()
        vanilla_p = set(rom_assets.portrait_ids())
        p_names = _vanilla_portrait_names()
        with self.lock:
            directory = self.path(slug)
            portraits = dict(self._portraits_doc(directory))
            packed = _pack_portrait(*_portrait_files(directory, portraits, portrait_id))
            used = vanilla_p | {int(k) for k in portraits if str(k).isdigit()}
            pid = next((i for i in rom_assets.encodable_new_portrait_ids() if i not in used), None)
            if pid is None:
                raise ProjectError("no free Huffman-encodable portrait IDs remaining")
            source = portraits.get(str(portrait_id), {}).get("name") or p_names.get(portrait_id) \
                or f"Portrait {portrait_id}"
            name = _clean_name(body.get("name"), f"{source} Copy"[:48])
            mug_rel, mini_rel = f"portraits/p_{pid}.png", f"portraits/p_{pid}_mini.png"
            _write_bytes(directory / mug_rel, packed["mug_png"])
            _write_bytes(directory / mini_rel, packed["mini_png"])
            _write_bytes(directory / f"portraits/p_{pid}.pal", _pal_text(packed["palette_bgr555"]))
            portraits[str(pid)] = {"name": name, "file": mug_rel, "mini": mini_rel}
            write_json(directory / "portraits.json", {"format": 1, "portraits": portraits})
            self._touch(directory)
            return {"id": pid, "name": name, "status": "new", "hasMini": True,
                    "file": mug_rel, "mini": mini_rel}

    def import_portrait_mini(self, slug, portrait_id, data):
        """Replace only the 32x32 mini-mug, quantized to the large portrait's palette."""
        raw = _decode_png_b64(require_object(data).get("pngBase64"))
        with self.lock:
            exported = self.export_portrait_sheet(slug, portrait_id)
            directory = self.path(slug)
            packed = _pack_portrait((directory / exported["file"]).read_bytes(),
                                    (directory / exported["mini"]).read_bytes())
            palette = packed["palette_bgr555"]
            try:
                width, height, rgba = fe8_gfx.decode_png(raw)
            except fe8_gfx.GfxError as error:
                raise ProjectError(f"portrait PNG error: {error}")
            rgba = fe8_gfx.resize_nearest(rgba, width, height, 32, 32)
            indices = fe8_gfx.quantize_16(rgba, 32, 32, fixed_palette_bgr555=palette)[0]
            _write_bytes(directory / exported["mini"],
                         fe8_gfx.encode_indexed_png(32, 32, indices, palette))
            self._touch(directory)
            return {"id": portrait_id, "file": exported["mini"]}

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
        req_size = body.get("size")
        if req_size is not None and req_size not in range(len(fe8_gfx.FRAME_SIZES)):
            raise ProjectError("sprite size must be 0 (16x16), 1 (16x32), 2 (32x32), 3 (48x48) or 4 (64x64)")
        if body.get("pngBase64") is None and req_size in fe8_gfx.GIANT_SIZES:
            raw = fe8_gfx.giant_template_png(req_size, _map_palettes()[0])  # "New Giant Sprite"
        else:
            raw = _decode_png_b64(body.get("pngBase64"))
        packed = _pack_standing(raw, req_size)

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
            previous = sprites.get(str(sid), {})
            sprites[str(sid)] = {**previous, "name": name, "size": packed["size_code"], "file": rel}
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
            size = sprites.get(key, {}).get("size", s_sizes.get(sprite_id, 0))
            existing = target.read_bytes() if target.is_file() else None
            if existing is None or not fe8_gfx.is_indexed_png(existing):
                source = existing or rom_assets.map_sprite_png(sprite_id, faction="player", strip=True)
                _write_bytes(target, _pack_standing(source, size)["sheet_png"])
            name = sprites.get(key, {}).get("name") or s_names.get(sprite_id) or f"Sprite {sprite_id}"
            sprites[key] = {**sprites.get(key, {}), "name": name, "size": size, "file": rel}
            write_json(directory / "sprites.json", {**doc, "format": 1, "sprites": sprites})
            self._touch(directory)
            return {"id": sprite_id, "file": rel, "path": str(target.resolve())}

    def _sprite_classes(self, directory):
        """{sprite id: [class ids using it]}, with the project's class edits applied."""
        sprite_of = {c["id"]: c["spriteId"] for c in rom_assets.classes()}
        with self.lock:
            edits = read_json(directory / "classes.json", {}).get("classes") or {}
        for key, entry in edits.items():
            if str(key).isdigit() and "spriteId" in entry:
                sprite_of[int(key)] = entry["spriteId"]
        users = {}
        for cid, sid in sorted(sprite_of.items()):
            users.setdefault(sid, []).append(cid)
        return users

    def _moving_source(self, directory, sprite_id, class_id=None):
        """(sprite id or None, class id or None) that owns the moving sheet shown for a sprite or class."""
        users = self._sprite_classes(directory)
        if sprite_id is None:
            sprite_id = next((sid for sid, ids in users.items() if class_id in ids), None)
        elif class_id is None:
            class_id = next(iter(users.get(sprite_id, [])), None)
        elif class_id not in users.get(sprite_id, []):
            raise ProjectError(f"class {class_id} does not use map sprite {sprite_id}")
        if self._sprites_doc(directory).get(str(sprite_id), {}).get("moving"):
            return sprite_id, class_id
        return None, class_id

    def _moving_bytes(self, directory, owner, class_id):
        """The moving sheet PNG in use: a sprite's own, else the class edit, else the ROM's."""
        if owner is not None:
            rel = self._sprites_doc(directory)[str(owner)]["moving"]
        else:
            if class_id is None:
                raise NotFound("this sprite has no moving sprite")
            entry = (read_json(directory / "sprites.json", {}).get("moving") or {}).get(str(class_id))
            rel = entry["file"] if entry else None
        if rel and (directory / rel).is_file():
            return (directory / rel).read_bytes()
        if owner is not None:
            raise NotFound(f"custom sprite {owner} moving file missing")
        return rom_assets.moving_map_sprite_strip_png(class_id, faction="player")

    def _moving_preview(self, raw, faction):
        if faction not in rom_assets.MAP_SPRITE_PALETTES:
            raise ProjectError(f"unknown faction {faction!r}")
        return fe8_gfx.render_indices_png(
            _pack_moving(raw)["strip_indices"], 480, 32, rom_assets.map_sprite_palette_bgr555(faction))

    def moving_sprite_png(self, slug, class_id, faction="player"):
        with self.lock:
            directory = self.path(slug)
            owner, _ = self._moving_source(directory, None, class_id)
            entry = (read_json(directory / "sprites.json", {}).get("moving") or {}).get(str(class_id))
            if owner is None and not (entry and (directory / entry["file"]).is_file()):
                return rom_assets.moving_map_sprite_strip_png(class_id, faction=faction)
            raw = self._moving_bytes(directory, owner, class_id)
        return self._moving_preview(raw, faction)

    def sprite_moving_png(self, slug, sprite_id, faction="player", class_id=None):
        with self.lock:
            directory = self.path(slug)
            raw = self._moving_bytes(directory, *self._moving_source(directory, sprite_id, class_id))
        return self._moving_preview(raw, faction)

    def _export_moving(self, directory, owner, class_id):
        """Make sure the moving sheet exists on disk as an indexed strip; return its relative path."""
        doc = read_json(directory / "sprites.json", {"format": 1, "sprites": {}})
        if owner is not None:
            rel = doc["sprites"][str(owner)]["moving"]
        else:
            moving = dict(doc.get("moving") or {})
            rel = moving.get(str(class_id), {}).get("file") or f"sprites/m_{class_id}.png"
        target = directory / rel
        existing = target.read_bytes() if target.is_file() else None
        if existing is None or not fe8_gfx.is_indexed_png(existing):
            raw = self._moving_bytes(directory, owner, class_id)
            _write_bytes(target, _pack_moving(raw)["strip_png"])
        if owner is None:
            moving[str(class_id)] = {"file": rel}
            write_json(directory / "sprites.json", {**doc, "format": 1, "moving": moving})
        self._touch(directory)
        return rel

    def export_moving_sprite_sheet(self, slug, class_id):
        """Export a 15-frame moving map sprite strip (480x32 PNG) into projects/<slug>/sprites/ for Aseprite."""
        if not (1 <= class_id <= 127):
            raise ProjectError("class id must be 1..127")
        with self.lock:
            directory = self.path(slug)
            owner, _ = self._moving_source(directory, None, class_id)
            rel = self._export_moving(directory, owner, class_id)
            return {"classId": class_id, "file": rel, "path": str((directory / rel).resolve())}

    def export_sprite_moving(self, slug, sprite_id, data=None):
        class_id = _class_id(require_object(data or {}))
        with self.lock:
            directory = self.path(slug)
            owner, class_id = self._moving_source(directory, sprite_id, class_id)
            rel = self._export_moving(directory, owner, class_id)
            return {"id": sprite_id, "classId": class_id, "file": rel, "path": str((directory / rel).resolve())}

    def import_sprite_moving(self, slug, sprite_id, data):
        """Replace a moving sheet. New custom sprites own theirs; vanilla ones edit a class's."""
        body = require_object(data)
        raw = _decode_png_b64(body.get("pngBase64"))
        class_id = _class_id(body)
        strip = _pack_moving(raw)["strip_png"]
        vanilla = sprite_id in rom_assets.sprite_ids()
        with self.lock:
            directory = self.path(slug)
            owner, class_id = self._moving_source(directory, sprite_id, class_id)
            doc = read_json(directory / "sprites.json", {"format": 1, "sprites": {}})
            if owner is None and (class_id is None or not vanilla):
                if str(sprite_id) not in (doc.get("sprites") or {}):
                    self.export_sprite_sheet(slug, sprite_id)
                    doc = read_json(directory / "sprites.json", None)
                owner = sprite_id
                doc["sprites"][str(owner)]["moving"] = f"sprites/s_{owner}_moving.png"
                write_json(directory / "sprites.json", doc)
            if owner is not None:
                rel = doc["sprites"][str(owner)]["moving"]
            else:
                moving = dict(doc.get("moving") or {})
                rel = moving.get(str(class_id), {}).get("file") or f"sprites/m_{class_id}.png"
                moving[str(class_id)] = {"file": rel}
                write_json(directory / "sprites.json", {**doc, "format": 1, "moving": moving})
            _write_bytes(directory / rel, strip)
            self._touch(directory)
            return {"id": sprite_id, "classId": class_id, "file": rel}

    def clone_sprite(self, slug, sprite_id, data=None):
        """Copy a vanilla or custom map sprite (standing + moving) to a new ID as editable indexed PNGs."""
        body = require_object(data or {})
        class_id = _class_id(body)
        rom_assets.load()
        vanilla_s = set(rom_assets.sprite_ids())
        s_names, s_sizes = _vanilla_sprite_meta()
        with self.lock:
            directory = self.path(slug)
            doc = read_json(directory / "sprites.json", {"format": 1, "sprites": {}})
            sprites = dict(doc.get("sprites") or {})
            entry = sprites.get(str(sprite_id))
            if entry:
                path = directory / entry["file"]
                if not path.is_file():
                    raise NotFound(f"custom sprite {sprite_id} file missing")
                raw, size = path.read_bytes(), entry.get("size")
            elif sprite_id in vanilla_s:
                raw = rom_assets.map_sprite_png(sprite_id, faction="player", strip=True)
                size = s_sizes.get(sprite_id, 0)
            else:
                raise NotFound(f"no map sprite {sprite_id}")
            packed = _pack_standing(raw, size)
            try:
                moving_raw = self._moving_bytes(directory, *self._moving_source(directory, sprite_id, class_id))
            except (NotFound, rom_assets.AssetNotFound):
                moving_raw = None
            used = vanilla_s | {int(k) for k in sprites if str(k).isdigit()}
            sid = next((i for i in range(max(vanilla_s, default=-1) + 1, SPRITE_MAX_ID + 1) if i not in used), None)
            if sid is None:
                raise ProjectError("no free map sprite IDs remaining (max 127)")
            source = (entry or {}).get("name") or s_names.get(sprite_id) or f"Sprite {sprite_id}"
            name = _clean_name(body.get("name"), f"{source} Copy"[:48])
            rel = f"sprites/s_{sid}.png"
            _write_bytes(directory / rel, packed["sheet_png"])
            sprites[str(sid)] = {"name": name, "size": packed["size_code"], "file": rel}
            moving_rel = None
            if moving_raw is not None:
                moving_rel = f"sprites/s_{sid}_moving.png"
                _write_bytes(directory / moving_rel, _pack_moving(moving_raw)["strip_png"])
                sprites[str(sid)]["moving"] = moving_rel
            write_json(directory / "sprites.json", {**doc, "format": 1, "sprites": sprites})
            self._touch(directory)
            return {"id": sid, "name": name, "size": packed["size_code"], "status": "new",
                    "file": rel, "moving": moving_rel}

    def delete_sprite(self, slug, sprite_id):
        """Delete a custom sprite, or reset a vanilla one (standing and moving edits)."""
        rom_assets.load()
        vanilla = sprite_id in rom_assets.sprite_ids()
        with self.lock:
            directory = self.path(slug)
            doc = read_json(directory / "sprites.json", {"format": 1, "sprites": {}})
            sprites = dict(doc.get("sprites") or {})
            moving = dict(doc.get("moving") or {})
            removed = []
            entry = sprites.pop(str(sprite_id), None)
            if entry:
                removed += [entry.get("file"), entry.get("moving")]
            if vanilla:
                for cid in self._sprite_classes(directory).get(sprite_id, []):
                    edit = moving.pop(str(cid), None)
                    if edit:
                        removed.append(edit["file"])
            if not entry and not removed:
                raise NotFound(f"no custom sprite {sprite_id}")
            for rel in removed:
                if rel and (directory / rel).is_file():
                    (directory / rel).unlink()
            write_json(directory / "sprites.json", {**doc, "format": 1, "sprites": sprites, "moving": moving})
            self._touch(directory)
            return {"deleted": sprite_id}

    def install_aseprite_palettes(self):
        """Write the FE8 unit faction palettes into Aseprite's palette folder."""
        rom = rom_assets.load()
        target = _aseprite_palettes_dir()
        files = []
        try:
            for faction, offset in fe8_gfx.MAP_PALETTE_OFFSETS.items():
                lines = ["GIMP Palette", f"Name: FE8 Unit ({faction})", "Columns: 16", "#"]
                for index in range(16):
                    r, g, b = fe8_gfx.bgr555_to_rgb(rom.u16(offset + 2 * index))
                    lines.append(f"{r:3d} {g:3d} {b:3d}\tIndex {index}")
                name = f"fe8-unit-{faction}.gpl"
                _write_bytes(target / name, ("\n".join(lines) + "\n").encode("ascii"))
                files.append(name)
        except OSError as error:
            raise ProjectError(f"could not write palettes to {target}: {error}")
        return {"path": str(target), "files": files}

    def install_paintdotnet_palettes(self):
        """Write the FE8 unit faction palettes into Paint.NET's Palettes folder (.txt AARRGGBB)."""
        rom = rom_assets.load()
        target = _paintdotnet_palettes_dir()
        files = []
        try:
            for faction, offset in fe8_gfx.MAP_PALETTE_OFFSETS.items():
                lines = [
                    "; paint.net Palette File",
                    f"; FE8 Unit ({faction}) - 16 colors (index 0 is transparent in FE8)",
                ]
                for index in range(16):
                    r, g, b = fe8_gfx.bgr555_to_rgb(rom.u16(offset + 2 * index))
                    lines.append(f"FF{r:02X}{g:02X}{b:02X}")
                name = f"fe8-unit-{faction}.txt"
                _write_bytes(target / name, ("\n".join(lines) + "\n").encode("ascii"))
                files.append(name)
        except OSError as error:
            raise ProjectError(f"could not write palettes to {target}: {error}")
        return {"path": str(target), "files": files}

    def get_studio_settings(self):
        with self.lock:
            saved = _read_studio_settings()
        aseprite = _find_aseprite() or ""
        paintdotnet = _find_paintdotnet() or ""
        return {
            "spriteEditor": saved.get("spriteEditor") or "",
            "asepriteExe": saved.get("asepriteExe") or "",
            "paintDotNetExe": saved.get("paintDotNetExe") or "",
            "detectedEditor": aseprite or paintdotnet,
            "detectedAseprite": aseprite,
            "detectedPaintDotNet": paintdotnet,
        }

    def put_studio_settings(self, data):
        body = require_object(data)
        updates = {}
        for key in ("spriteEditor", "asepriteExe", "paintDotNetExe"):
            if key not in body:
                continue
            val = body.get(key, "")
            if not isinstance(val, str):
                raise ProjectError(f"{key} must be a string")
            cleaned = val.strip().strip('"')
            if cleaned and not (Path(cleaned).is_file() or shutil.which(cleaned)):
                raise ProjectError(f"editor executable not found: {cleaned}")
            updates[key] = cleaned
        with self.lock:
            saved = _read_studio_settings()
            for key, cleaned in updates.items():
                if cleaned:
                    saved[key] = cleaned
                else:
                    saved.pop(key, None)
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
        try:
            files = fe8_banim.sheet_files(info)
        except fe8_banim.BanimError as error:
            raise ProjectError(str(error))
        # "sheets" is empty for an older animation that shares one sheet.png.
        main = next((files[n] for n in ("melee_attack", "stand") if n in files), next(iter(files.values()))) \
            if files else "sheet.png"
        return {"id": anim_id, "name": info.get("name", ""), "sourceAnimId": info.get("sourceAnimId"),
                "file": f"{rel}/{main}", "path": str((directory / main).resolve()),
                "sheets": {n: f"{rel}/{f}" for n, f in (files or {}).items()},
                "modes": modes}

    def list_battle_anims(self, slug):
        with self.lock:
            ids = fe8_banim.anim_dirs(self.path(slug))
            return {"anims": [self._banim_summary(slug, i) for i in ids]}

    def get_battle_anim(self, slug, anim_id):
        with self.lock:
            return self._banim_summary(slug, anim_id)

    def export_battle_anim(self, slug, anim_id, data=None, source_id=None):
        """Export a vanilla animation for editing. Existing edits are kept unless overwrite.

        With "mode", "file" in the result is the spritesheet that holds that mode.
        """
        body = require_object(data or {})
        overwrite = body.get("overwrite") is True
        mode = body.get("mode")
        if mode is not None and mode not in fe8_banim.MODE_NAMES:
            raise ProjectError(f"mode must be one of {', '.join(fe8_banim.MODE_NAMES)}")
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
            summary = self._banim_summary(slug, anim_id)
            if mode is not None and summary["sheets"]:
                if mode not in summary["sheets"]:
                    raise ProjectError(f"battle animation {anim_id} has no {mode} spritesheet (nothing is drawn)")
                summary["file"] = summary["sheets"][mode]
                summary["path"] = str((self.path(slug) / summary["file"]).resolve())
            return summary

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

    # ---------- Animated map tiles (projects/<slug>/tile_anims/<id>/) ----------

    def _anim_dir(self, slug, anim_id):
        if not isinstance(anim_id, str) or not fe8_tileanim.ID_PATTERN.fullmatch(anim_id):
            raise ProjectError("animation id must be 1..32 lower-case letters, digits, '-' or '_'")
        return self.path(slug) / "tile_anims" / anim_id

    def _anim_info(self, directory, anim_id):
        if not (directory / "tileanim.json").is_file():
            raise NotFound(f"no tile animation {anim_id!r}")
        try:
            return fe8_tileanim.load_info(directory)
        except fe8_tileanim.TileAnimError as error:
            raise ProjectError(str(error))

    def _anim_summary(self, slug, anim_id):
        """tileanim.json plus paths; "error" says why the current files would not build."""
        directory = self._anim_dir(slug, anim_id)
        summary = {"id": anim_id, "file": f"tile_anims/{anim_id}/sheet.png",
                   "path": str((directory / "sheet.png").resolve()), "error": None, "name": anim_id,
                   "source": None, "tileset": None, "target": None, "tilesPerFrame": 0,
                   "paletteBank": 0, "frames": []}
        try:
            info = self._anim_info(directory, anim_id)
            summary.update({k: info[k] for k in ("name", "source", "tileset", "target",
                                                "tilesPerFrame", "paletteBank", "frames") if k in info})
            # The sheet decides the frame count.
            summary["frames"] = [{"duration": t} for t, _ in fe8_tileanim.load(directory)[1]]
        except (ProjectError, fe8_tileanim.TileAnimError) as error:
            summary["error"] = str(error)
        return summary

    def _tileset_palette160(self, slug, tileset_id):
        """The project's colours for a tileset, or None when it keeps the vanilla ones."""
        stored = read_json(self._tileset_doc_path(slug, tileset_id), {})
        custom = stored.get("palette")
        return tuple(custom) if isinstance(custom, list) and len(custom) == 160 else None

    def _anim_tileset(self, slug, tileset_id):
        """(tileset entry, 160 BGR555 colours as the project has them)."""
        data = rom_assets.load().data
        if type(tileset_id) is not int:
            raise ProjectError("tileset must be an integer")
        try:
            source, info = fe8_tileset.source_entry(data, self.path(slug), tileset_id)
        except fe8_tileset.TilesetError as error:
            raise NotFound(str(error))
        entry = source if info is None else {**source, "id": tileset_id, "chapters": [],
                                             "source": source["id"]}
        return entry, self._tileset_palette160(slug, tileset_id) or fe8_tileanim.tileset_palette(data, entry)

    def list_tile_anims(self, slug):
        with self.lock:
            data = rom_assets.load().data
            ids = fe8_tileanim.anim_dirs(self.path(slug))
            return {
                "anims": [self._anim_summary(slug, i) for i in ids],
                "vanilla": [{"objAnimId": i, "tilesPerFrame": len(frames[0][1]) // 32,
                             "frames": [{"duration": t} for t, _ in frames]}
                            for i in fe8_tileanim.vanilla_anim_ids(data)
                            for frames in [fe8_tileanim.vanilla_frames(data, i)]],
                "tilesets": [{"tileset": t["id"],
                              "objAnimIds": [{"objAnimId": i, "chapters": chapters} for i, chapters
                                             in fe8_tileanim.tileset_anim_ids(
                                                 data, t.get("source", t["id"])).items()]}
                             for t in [*fe8_tileanim.tilesets(data), *self._clone_anim_entries(slug)]],
            }

    def _clone_anim_entries(self, slug):
        """Cloned tilesets as {"id", "source"}: they animate like their source."""
        vanilla = {t["id"] for t in rom_assets.tilesets()}
        for tileset_id, folder in fe8_tileset.tileset_dirs(self.path(slug)).items():
            if tileset_id not in vanilla:
                try:
                    yield {"id": tileset_id, "source": fe8_tileset.load_info(folder)["sourceTilesetId"]}
                except fe8_tileset.TilesetError:
                    continue

    def _anim_targets(self, slug, skip):
        """(directory, tileanim.json) of the other animations."""
        for other, directory in fe8_tileanim.anim_dirs(self.path(slug)).items():
            if other != skip:
                try:
                    yield directory, fe8_tileanim.load_info(directory)
                except fe8_tileanim.TileAnimError:
                    continue  # reported by its own summary

    def _clear_anim_target(self, slug, target, keep):
        """Only one animation may take a target."""
        for directory, info in self._anim_targets(slug, keep):
            if info.get("target") == target:
                info["target"] = None
                fe8_tileanim.save_info(directory, info)

    def export_tile_anim(self, slug, data):
        """Export a vanilla objAnimId as `anim<id>`. Existing edits are kept unless overwrite."""
        body = require_object(data)
        anim, overwrite = body.get("objAnimId"), body.get("overwrite") is True
        with self.lock:
            rom = rom_assets.load().data
            if type(anim) is not int or anim not in fe8_tileanim.vanilla_anim_ids(rom):
                raise ProjectError(f"no vanilla tile animation {anim!r}")
            tileset_id = body.get("tileset")
            if tileset_id is None:
                tileset_id = next(t["id"] for t in fe8_tileanim.tilesets(rom)
                                  if anim in fe8_tileanim.tileset_anim_ids(rom, t["id"]))
            entry, palette = self._anim_tileset(slug, tileset_id)
            anim_id = f"anim{anim}"
            directory = self._anim_dir(slug, anim_id)
            if overwrite or not (directory / "tileanim.json").is_file():
                frames = fe8_tileanim.vanilla_frames(rom, anim)
                target = {"objAnimId": anim}
                taken = any(info.get("target") == target for _, info in self._anim_targets(slug, anim_id))
                fe8_tileanim.create(
                    directory, frames, name=f"Animation {anim}", source=anim, tileset_id=tileset_id,
                    palette160=palette, target=None if taken else target,
                    bank=fe8_tileanim.default_bank(rom, entry, len(frames[0][1]) // 32))
                self._touch(self.path(slug))
            return self._anim_summary(slug, anim_id)

    def new_tile_anim(self, slug, data):
        """Create a draft animation: a copy of another one ("clone": id), of a vanilla one
        ("source": objAnimId) or of the tileset's own static tiles."""
        body = require_object(data)
        anim_id, clone, source = body.get("id"), body.get("clone"), body.get("source")
        with self.lock:
            directory = self._anim_dir(slug, anim_id)
            if directory.exists() or re.fullmatch(r"anim\d+", anim_id):
                raise ProjectError(f"animation {anim_id!r} already exists or is a reserved name")
            rom = rom_assets.load().data
            entry, palette = self._anim_tileset(slug, body.get("tileset"))
            bank = None
            try:
                if clone is not None:
                    info, frames = fe8_tileanim.load(self._anim_dir(slug, clone))
                    source, bank = info.get("source"), info["paletteBank"]
                elif source is not None:
                    frames = fe8_tileanim.vanilla_frames(rom, source)
                else:
                    start = fe8_tileanim.FIRST_TILE * 32
                    strip = (self._edited_gfx(slug, entry["id"]) or fe8_tileanim.tileset_gfx(rom, entry))[start:start + 64 * 32].ljust(64 * 32, b"\0")
                    frames = [(30, strip), (30, strip)]
            except fe8_tileanim.TileAnimError as error:
                raise ProjectError(str(error))
            if bank is None:
                bank = fe8_tileanim.default_bank(rom, entry, len(frames[0][1]) // 32)
            fe8_tileanim.create(directory, frames, name=_clean_name(body.get("name"), anim_id),
                                source=source, tileset_id=entry["id"], palette160=palette, bank=bank)
            self._touch(self.path(slug))
            return self._anim_summary(slug, anim_id)

    def put_tile_anim(self, slug, anim_id, data):
        """Edit name, target, paletteBank and frames.

        frames is the whole new list of {"duration", "from"?}: "from" is the current
        frame whose pixels it takes (default: the frame at the same position, or the last).
        """
        require_object(data)
        unknown = sorted(set(data) - {"name", "target", "paletteBank", "frames"})
        if unknown:
            raise ProjectError(f"unknown tile animation field {unknown[0]!r}")
        with self.lock:
            directory = self._anim_dir(slug, anim_id)
            info = self._anim_info(directory, anim_id)
            previous = {name: (directory / name).read_bytes() for name in ("tileanim.json", "sheet.png")
                        if (directory / name).is_file()}
            try:
                if "name" in data:
                    info["name"] = _clean_name(data["name"], anim_id)
                if "target" in data:
                    fe8_tileanim.check_target(data["target"])
                    info["target"] = data["target"]
                pixels = None
                if "frames" in data or "paletteBank" in data:
                    current = fe8_tileanim.load(directory)[1]
                    pixels = [gfx for _, gfx in current]
                    info["frames"] = [{"duration": t} for t, _ in current]
                if "frames" in data:
                    frames = data["frames"]
                    if not isinstance(frames, list) or not all(isinstance(f, dict) for f in frames):
                        raise ProjectError("frames must be a list of objects")
                    picked = [f.get("from", min(n, len(pixels) - 1)) for n, f in enumerate(frames)]
                    if not all(type(i) is int and 0 <= i < len(pixels) for i in picked):
                        raise ProjectError("frame \"from\" must name an existing frame")
                    pixels = [pixels[i] for i in picked]
                    info["frames"] = [{"duration": f.get("duration")} for f in frames]
                if "paletteBank" in data:
                    bank = data["paletteBank"]
                    if type(bank) is not int or not 0 <= bank < 10:
                        raise ProjectError("paletteBank must be 0..9")
                    palette = self._anim_tileset(slug, info.get("tileset"))[1]
                    info.update(paletteBank=bank, colors=list(palette[bank * 16:bank * 16 + 16]))
                fe8_tileanim.save_info(directory, info)
                fe8_tileanim.load_info(directory)
                if pixels is not None:
                    fe8_tileanim.write_sheet(directory, pixels, info["colors"])
                if info.get("target") and "target" in data:
                    self._check_anim_target(info["target"])
            except (ProjectError, fe8_tileanim.TileAnimError) as error:
                for name, content in previous.items():
                    (directory / name).write_bytes(content)
                raise ProjectError(str(error))
            if data.get("target"):
                self._clear_anim_target(slug, data["target"], anim_id)
            self._touch(self.path(slug))
            return self._anim_summary(slug, anim_id)

    @staticmethod
    def _check_anim_target(target):
        rom = rom_assets.load().data
        (kind, value), = target.items()
        if kind == "objAnimId" and value not in fe8_tileanim.vanilla_anim_ids(rom):
            raise ProjectError(f"no vanilla tile animation {value}")
        if kind == "tileset":
            fe8_tileanim.tileset(rom, value)
        if kind == "chapter" and not 0 <= value < fe8_tileanim.CHAPTER_COUNT:
            raise ProjectError(f"no ROM chapter {value}")

    def delete_tile_anim(self, slug, anim_id):
        with self.lock:
            directory = self._anim_dir(slug, anim_id)
            if not directory.is_dir():
                raise NotFound(f"no tile animation {anim_id!r}")
            shutil.rmtree(directory)
            self._touch(self.path(slug))
            return {"deleted": anim_id}

    def tile_anim_frames(self, slug, tileset_id, anim_id=None, obj_anim_id=None, bank=None):
        """Tile strip frames of a project (`anim_id`) or vanilla animation in a tileset's bank."""
        with self.lock:
            rom = rom_assets.load().data
            entry, palette = self._anim_tileset(slug, tileset_id)
            try:
                if anim_id is not None:
                    directory = self._anim_dir(slug, anim_id)
                    info = self._anim_info(directory, anim_id)
                    frames = fe8_tileanim.load(directory)[1]
                    bank = info["paletteBank"] if bank is None else bank
                else:
                    frames = fe8_tileanim.vanilla_frames(rom, obj_anim_id)
                    if bank is None:
                        bank = fe8_tileanim.default_bank(rom, entry, len(frames[0][1]) // 32)
            except fe8_tileanim.TileAnimError as error:
                raise ProjectError(str(error))
            if not 0 <= bank < 10:
                raise ProjectError("bank must be 0..9")
        colors = palette[bank * 16:bank * 16 + 16]
        return {"paletteBank": bank, "tilesPerFrame": len(frames[0][1]) // 32,
                "frames": [{"duration": ticks, "image": _png_url(rom_assets.tile_strip_png(gfx, colors))}
                           for ticks, gfx in frames]}

    def tile_anim_preview(self, slug, tileset_id, chapter=None):
        """What the map of a tileset (on ROM slot `chapter`) animates: the animated metatiles
        per frame, from the project's animation when one applies, else vanilla."""
        with self.lock:
            rom = rom_assets.load().data
            entry, _ = self._anim_tileset(slug, tileset_id)
            custom = self._tileset_palette160(slug, tileset_id)
            source_id = entry.get("source", tileset_id)
            vanilla = fe8_tileanim.tileset_anim_ids(rom, source_id)
            gfx = self._edited_gfx(slug, tileset_id)
            if chapter is not None and chapter in entry["chapters"]:
                anim = fe8_tileanim.chapter_anim_id(rom, chapter)
            else:
                # A cloned tileset patches whichever slot uses it, so chapter targets still apply.
                chapter, anim = chapter if "source" in entry else None, next(iter(vanilla), 0)
            found = {(kind, value): (name, directory)
                     for name, directory in fe8_tileanim.anim_dirs(self.path(slug)).items()
                     for info in [self._readable_anim(directory)] if info and info.get("target")
                     for kind, value in info["target"].items()}
            # Same precedence as the build.
            match = next((found[key] for key in (("chapter", chapter), ("tileset", source_id),
                                                 ("objAnimId", anim)) if key in found), None)
            frames, source, problem = None, None, None
            if match:
                try:
                    frames, source = fe8_tileanim.load(match[1])[1], match[0]
                except fe8_tileanim.TileAnimError as error:
                    problem = f"{match[0]}: {error}"
            if frames is None:
                frames = fe8_tileanim.vanilla_frames(rom, anim) if anim in fe8_tileanim.vanilla_anim_ids(rom) else []
        metatiles, images = [], []
        if frames:
            metatiles, images = rom_assets.tile_anim_overlay(
                source_id, tuple(g for _, g in frames), custom, gfx)
        return {"objAnimId": anim, "source": source, "error": problem, "metatiles": metatiles,
                "frames": [{"duration": ticks, "image": _png_url(image)}
                           for (ticks, _), image in zip(frames, images)]}

    @staticmethod
    def _readable_anim(directory):
        try:
            return fe8_tileanim.load_info(directory)
        except fe8_tileanim.TileAnimError:
            return None

    # ---------- Tileset graphics (projects/<slug>/custom_tilesets/<id>/) ----------

    def _edited_gfx(self, slug, tileset_id):
        """The project's 4bpp graphics of a tileset, or None when they are vanilla."""
        data = rom_assets.load().data
        project = self.path(slug)
        try:
            source, info = fe8_tileset.source_entry(data, project, tileset_id)
            if info is None and not any(fe8_tileset.sheet_owner(data, project, tileset_id, s)
                                        for s in fe8_tileset.SHEETS):
                return None
            return fe8_tileset.combined_gfx(data, project, tileset_id)
        except fe8_tileset.TilesetError as error:
            raise ProjectError(str(error))

    def _tileset_info(self, slug, tileset_id):
        """(tileset.json, its directory); a fresh one for an untouched vanilla tileset."""
        entry = self._tileset(slug, tileset_id)
        directory = self.path(slug) / "custom_tilesets" / str(tileset_id)
        if (directory / "tileset.json").is_file():
            try:
                return fe8_tileset.load_info(directory), directory
            except fe8_tileset.TilesetError as error:
                raise ProjectError(str(error))
        bank = fe8_tileset.default_bank(rom_assets.load().data, entry)
        return {"format": 1, "id": tileset_id, "name": f"Tileset {tileset_id}",
                "sourceTilesetId": tileset_id, "previewBank": bank,
                "colors": self._bank_colors(slug, tileset_id, bank), "sheets": {}}, directory

    def _bank_colors(self, slug, tileset_id, bank):
        source = self._tileset(slug, tileset_id).get("sourceTilesetId", tileset_id)
        palette = (self._tileset_palette160(slug, tileset_id)
                   or rom_assets.tileset_palette_bgr555(source))
        return list(palette[bank * 16:bank * 16 + 16])

    def _recolor_sheets(self, slug, tileset_id):
        """Give the sheets a tileset edits the colours of its preview bank."""
        data, project = rom_assets.load().data, self.path(slug)
        for sheet in fe8_tileset.SHEETS:
            try:
                owner = fe8_tileset.sheet_owner(data, project, tileset_id, sheet)
                if owner is None:
                    continue
                directory, info = owner
                path = directory / f"{sheet}.png"
                blob = fe8_tileset.read_png(path, info["colors"], info["sheets"][sheet])
                info["colors"] = self._bank_colors(slug, int(directory.name), info["previewBank"])
                fe8_tileset.write_png(path, blob, info["colors"])
                fe8_tileset.save_info(directory, info)
            except fe8_tileset.TilesetError:
                continue  # a broken sheet stays as the artist left it

    def _sheet_owners(self, slug, tileset_id):
        """[(directory, info)] of the edited sheets a tileset uses, once per directory.

        A vanilla tileset sharing an `obj` asset finds them in another tileset's directory.
        """
        data, project = rom_assets.load().data, self.path(slug)
        owners = {}
        for sheet in fe8_tileset.SHEETS:
            try:
                owner = fe8_tileset.sheet_owner(data, project, tileset_id, sheet)
            except fe8_tileset.TilesetError:
                continue  # reported by get_tileset_graphics
            if owner:
                owners.setdefault(owner[0], owner[1])
        return list(owners.items())

    def get_tileset_graphics(self, slug, tileset_id):
        """What can be edited in Aseprite; "error" says why the files would not build."""
        with self.lock:
            entry = self._tileset(slug, tileset_id)
            info, _ = self._tileset_info(slug, tileset_id)
            data, project = rom_assets.load().data, self.path(slug)
            files, error = {}, None
            for sheet in fe8_tileset.SHEETS:
                if not entry[sheet]:
                    continue
                files[sheet] = None
                try:
                    owner = fe8_tileset.sheet_owner(data, project, tileset_id, sheet)
                    if owner:
                        files[sheet] = f"custom_tilesets/{owner[0].name}/{sheet}.png"
                    fe8_tileset.sheet_gfx(data, project, tileset_id, sheet)
                except fe8_tileset.TilesetError as problem:
                    error = str(problem)
            custom = bool(entry.get("custom"))
            # The bank the sheet on disk is coloured with.
            bank = next((owner["previewBank"] for _, owner in self._sheet_owners(slug, tileset_id)),
                        info["previewBank"])
            return {"id": tileset_id, "custom": custom, "name": info["name"],
                    "sourceTilesetId": info["sourceTilesetId"], "previewBank": bank,
                    "files": files, "error": error,
                    "shared": {} if custom else {
                        sheet: [t["id"] for t in rom_assets.tilesets()
                                if t[sheet] == entry[sheet] and t["id"] != tileset_id]
                        for sheet in files}}

    def export_tileset_sheet(self, slug, tileset_id, data):
        """Write obj1.png / obj2.png for Aseprite. Existing edits are kept unless overwrite."""
        body = require_object(data)
        sheet, overwrite = body.get("sheet", "obj1"), body.get("overwrite") is True
        with self.lock:
            entry = self._tileset(slug, tileset_id)
            if sheet not in fe8_tileset.SHEETS or not entry[sheet]:
                raise ProjectError(f"tileset {tileset_id} has no sheet {sheet!r}")
            rom, project = rom_assets.load().data, self.path(slug)
            try:
                owner = fe8_tileset.sheet_owner(rom, project, tileset_id, sheet)
                if owner is None or overwrite:
                    info, directory = self._tileset_info(slug, tileset_id) if owner is None else owner[::-1]
                    source = entry.get("sourceTilesetId", tileset_id)
                    asset = next(t for t in rom_assets.tilesets() if t["id"] == source)[sheet]
                    blob = fe8_tileset.vanilla_asset(rom, asset)
                    info["sheets"][sheet] = len(blob) // 32
                    fe8_tileset.save_info(directory, info)
                    fe8_tileset.write_png(directory / f"{sheet}.png", blob, info["colors"])
                    self._touch(project)
                else:
                    directory = owner[0]
            except fe8_tileset.TilesetError as error:
                raise ProjectError(str(error))
            path = directory / f"{sheet}.png"
            return {"file": f"custom_tilesets/{directory.name}/{sheet}.png", "path": str(path.resolve())}

    def put_tileset_graphics(self, slug, tileset_id, data):
        """Rename a tileset or change the palette bank its sheets are previewed in."""
        require_object(data)
        unknown = sorted(set(data) - {"name", "previewBank"})
        if unknown:
            raise ProjectError(f"unknown tileset field {unknown[0]!r}")
        with self.lock:
            info, directory = self._tileset_info(slug, tileset_id)
            if "name" in data:
                info["name"] = _clean_name(data["name"], f"Tileset {tileset_id}")
            bank = data.get("previewBank", info["previewBank"])
            if type(bank) is not int or not 0 <= bank < 10:
                raise ProjectError("previewBank must be 0..9")
            changed, info["previewBank"] = bank != info["previewBank"], bank
            fe8_tileset.save_info(directory, info)
            if "previewBank" in data:
                # A shared sheet is coloured by the bank of the directory that holds it.
                for owner_dir, owner in self._sheet_owners(slug, tileset_id):
                    if owner["previewBank"] != bank:
                        owner["previewBank"], changed = bank, True
                        fe8_tileset.save_info(owner_dir, owner)
            if changed:
                self._recolor_sheets(slug, tileset_id)
                # Without sheets of its own there was nothing to recolour.
                info = fe8_tileset.load_info(directory)
                if not any((directory / f"{s}.png").is_file() for s in fe8_tileset.SHEETS):
                    info["colors"] = self._bank_colors(slug, tileset_id, bank)
                    fe8_tileset.save_info(directory, info)
            self._touch(self.path(slug))
            return self.get_tileset_graphics(slug, tileset_id)

    def clone_tileset(self, slug, tileset_id, data):
        """Copy a tileset as the project has it (graphics, palette, config) to a new id."""
        body = require_object(data)
        with self.lock:
            entry = self._tileset(slug, tileset_id)
            rom, project = rom_assets.load().data, self.path(slug)
            vanilla = rom_assets.tilesets()
            source = entry.get("sourceTilesetId", tileset_id)
            new_id = max([len(vanilla), *fe8_tileset.tileset_dirs(project)]) + 1
            if new_id > fe8_tileset.MAX_CUSTOM_ID:
                raise ProjectError("no free tileset id")
            current, _ = self._tileset_info(slug, tileset_id)
            stored = read_json(self._tileset_doc_path(slug, tileset_id), {})
            name = _clean_name(body.get("name"), f"Tileset {new_id}")
            bank = current["previewBank"]
            palette = list(self._tileset_palette160(slug, tileset_id)
                           or rom_assets.tileset_palette_bgr555(source))
            colors = palette[bank * 16:bank * 16 + 16]
            try:
                sheets = {s: fe8_tileset.sheet_gfx(rom, project, tileset_id, s) for s in fe8_tileset.SHEETS}
            except fe8_tileset.TilesetError as error:
                raise ProjectError(str(error))
            sheets = {s: blob for s, blob in sheets.items() if blob is not None}
            directory = project / "custom_tilesets" / str(new_id)
            directory.mkdir(parents=True)
            for sheet, blob in sheets.items():
                fe8_tileset.write_png(directory / f"{sheet}.png", blob, colors)
            fe8_tileset.save_info(directory, {
                "format": 1, "id": new_id, "name": name, "sourceTilesetId": source,
                "assets": fe8_tileset.virtual_assets(new_id, bool(entry["obj2"])),
                "previewBank": bank, "colors": colors,
                "sheets": {s: len(blob) // 32 for s, blob in sheets.items()},
                "palette": palette, "terrain": stored.get("terrain", {}),
                "brushes": stored.get("brushes", [])})
            self._touch(project)
            return self.get_tileset_graphics(slug, new_id)

    def delete_tileset_graphics(self, slug, tileset_id):
        """Delete a cloned tileset, or give a vanilla one its own graphics back."""
        with self.lock:
            entry = self._tileset(slug, tileset_id)
            rom, project = rom_assets.load().data, self.path(slug)
            if entry.get("custom"):
                used = []
                for path in sorted((project / "maps").glob("*.json")):
                    ids = read_json(path).get("tileset") or {}
                    if ids.get("obj1") == entry["obj1"]:
                        used.append(path.stem)
                if used:
                    raise ProjectError(f"tileset {tileset_id} is used by map(s) {', '.join(used)}")
                shutil.rmtree(project / "custom_tilesets" / str(tileset_id))
            else:
                for sheet in fe8_tileset.SHEETS:
                    while entry[sheet]:
                        try:
                            owner = fe8_tileset.sheet_owner(rom, project, tileset_id, sheet)
                        except fe8_tileset.TilesetError as error:
                            raise ProjectError(str(error))
                        if owner is None:
                            break
                        (owner[0] / f"{sheet}.png").unlink()
                        owner[1]["sheets"].pop(sheet, None)
                        fe8_tileset.save_info(owner[0], owner[1])
            self._touch(project)
            return {"deleted": tileset_id}

    def open_asset_file(self, slug, data):
        """Open an exported project asset PNG in Aseprite, Paint.NET, or the default image editor."""
        body = require_object(data)
        rel = body.get("file")
        if not isinstance(rel, str) or not rel.strip():
            raise ProjectError("file is required")
        editor = body.get("editor")
        if editor is not None and editor not in ("aseprite", "paintdotnet"):
            raise ProjectError("editor must be 'aseprite' or 'paintdotnet'")
        with self.lock:
            directory = self.path(slug).resolve()
            target = (directory / rel).resolve()
            if directory not in target.parents or not target.is_file():
                raise NotFound(f"asset file {rel!r} not found")
        if editor is None:
            return _open_file_in_aseprite(target)
        return _open_file_in_aseprite(target, editor=editor)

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
                    packed = _pack_standing(path.read_bytes(), entry.get("size"))
                    png_bytes = fe8_gfx.render_indices_png(
                        packed["sheet_indices"], packed["width"], packed["height"] * 3,
                        rom_assets.map_sprite_palette_bgr555(faction))
                    return png_bytes if strip else fe8_gfx.crop_sprite_frame_png(png_bytes, frame)
                raise NotFound(f"custom sprite {sprite_id} file missing")
        return rom_assets.map_sprite_png(sprite_id, faction=faction, frame=frame, strip=strip)
