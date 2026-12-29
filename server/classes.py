"""Class catalog overlay per project (projects/<slug>/classes.json).

Mixed into projects.ProjectStore. Allows editing any vanilla FE8 class (1..127)
in-place: name, description, promotion, map sprite, slow walking, class card
portrait, base stats, stat caps, growths, promotion gains, attributes, and
weapon ranks.
"""
import sys
from pathlib import Path

from storage import NotFound, ProjectError, read_json, require_object, write_json

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import fe8_banim  # noqa: E402

BASE_STAT_KEYS = ("hp", "pow", "skl", "spd", "def", "res", "con", "mov")
MAX_STAT_KEYS = ("hp", "pow", "skl", "spd", "def", "res", "con")
GROWTH_KEYS = ("hp", "pow", "skl", "spd", "def", "res", "lck")
PROMO_KEYS = ("hp", "pow", "skl", "spd", "def", "res")
MAX_FOOTPRINT = 3  # tiles per side of a multi-tile unit


def _clean_text(value, field, max_len):
    if not isinstance(value, str):
        raise ProjectError(f"{field} must be a string")
    text = value.strip()
    if len(text) > max_len:
        raise ProjectError(f"{field} must be at most {max_len} characters")
    return text


def _int_range(value, field, lo, hi):
    if type(value) is not int or not (lo <= value <= hi):
        raise ProjectError(f"{field} must be an integer in {lo}..{hi}")
    return value


def _merge_class(base, override):
    merged = {
        **base,
        "baseStats": dict(base["baseStats"]),
        "maxStats": dict(base["maxStats"]),
        "growths": dict(base["growths"]),
        "promoGains": dict(base["promoGains"]),
        "weaponRanks": list(base["weaponRanks"]),
        "battleAnims": list(base["battleAnims"]),
        "footprint": list(base.get("footprint", (1, 1))),
        "status": "vanilla",
    }
    if not override:
        return merged
    merged["status"] = "edited"
    for key in ("name", "description", "promotion", "spriteId", "slowWalking", "defaultPortrait", "attributes"):
        if key in override:
            merged[key] = override[key]
    for group in ("baseStats", "maxStats", "growths", "promoGains"):
        if group in override:
            merged[group].update(override[group])
    if "footprint" in override:
        merged["footprint"] = list(override["footprint"])
    if "weaponRanks" in override:
        merged["weaponRanks"] = list(override["weaponRanks"])
    for slot, anim_id in override.get("battleAnims", {}).items():
        if int(slot) < len(merged["battleAnims"]):
            merged["battleAnims"][int(slot)] = {**merged["battleAnims"][int(slot)], "animId": anim_id,
                                               "animName": f"custom anim {anim_id}"}
    return merged


def _validate_patch(data):
    require_object(data)
    patch = {}
    if "name" in data:
        name = _clean_text(data["name"], "name", 24)
        if not name:
            raise ProjectError("name cannot be empty")
        patch["name"] = name
    if "description" in data:
        patch["description"] = _clean_text(data["description"], "description", 120)
    if "promotion" in data:
        patch["promotion"] = _int_range(data["promotion"], "promotion", 0, 127)
    if "spriteId" in data:
        patch["spriteId"] = _int_range(data["spriteId"], "spriteId", 0, 127)
    if "slowWalking" in data:
        patch["slowWalking"] = _int_range(data["slowWalking"], "slowWalking", 0, 1)
    if "defaultPortrait" in data:
        patch["defaultPortrait"] = _int_range(data["defaultPortrait"], "defaultPortrait", 0, 510)
    if "attributes" in data:
        patch["attributes"] = _int_range(data["attributes"], "attributes", 0, 0xFFFFFFFF)

    for group, keys, lo, hi in (
        ("baseStats", BASE_STAT_KEYS, 0, 60),
        ("maxStats", MAX_STAT_KEYS, 0, 80),
        ("growths", GROWTH_KEYS, 0, 255),
        ("promoGains", PROMO_KEYS, -20, 30),
    ):
        if group in data:
            obj = require_object(data[group])
            unknown = set(obj) - set(keys)
            if unknown:
                raise ProjectError(f"unknown {group} fields: {sorted(unknown)}")
            patch[group] = {k: _int_range(v, f"{group}.{k}", lo, hi) for k, v in obj.items()}

    if "weaponRanks" in data:
        ranks = data["weaponRanks"]
        if not isinstance(ranks, list) or len(ranks) != 8:
            raise ProjectError("weaponRanks must be a list of 8 integers")
        patch["weaponRanks"] = [_int_range(v, f"weaponRanks[{i}]", 0, 255) for i, v in enumerate(ranks)]

    if "footprint" in data:  # [width, height] in map tiles
        size = data["footprint"]
        if not isinstance(size, list) or len(size) != 2:
            raise ProjectError("footprint must be [width, height]")
        patch["footprint"] = [_int_range(v, f"footprint[{i}]", 1, MAX_FOOTPRINT) for i, v in enumerate(size)]

    if "battleAnims" in data:  # {slot number: battle animation id}
        obj = require_object(data["battleAnims"])
        if not all(k.isdigit() and int(k) < 16 for k in obj):
            raise ProjectError("battleAnims keys must be slot numbers 0..15")
        patch["battleAnims"] = {str(int(k)): _int_range(v, f"battleAnims.{k}", 1, 511) for k, v in obj.items()}
    return patch


class ClassesMixin:
    @staticmethod
    def _classes_doc(directory):
        doc = read_json(directory / "classes.json", {"format": 1, "classes": {}})
        classes = doc.get("classes")
        return classes if isinstance(classes, dict) else {}

    def class_catalog(self, slug, base_classes):
        with self.lock:
            directory = self.path(slug)
            overrides = self._classes_doc(directory)
        return {"classes": [_merge_class(c, overrides.get(str(c["id"]))) for c in base_classes]}

    def put_class(self, slug, class_id, data, base_classes):
        by_id = {c["id"]: c for c in base_classes}
        if class_id not in by_id:
            raise NotFound(f"no class {class_id}")
        patch = _validate_patch(data)
        base = by_id[class_id]
        with self.lock:
            directory = self.path(slug)
            overrides = dict(self._classes_doc(directory))
            existing = dict(overrides.get(str(class_id), {}))
            merged = _merge_class(base, existing)
            for k, v in patch.items():
                if k in ("baseStats", "maxStats", "growths", "promoGains"):
                    merged[k].update(v)
                elif k != "battleAnims":
                    merged[k] = v

            anims = {**existing.get("battleAnims", {}), **patch.get("battleAnims", {})}
            custom = fe8_banim.anim_dirs(directory)
            for slot, anim_id in anims.items():
                if int(slot) >= len(base["battleAnims"]):
                    raise ProjectError(f"class {class_id} has no battle animation slot {slot}")
                if anim_id > fe8_banim.VANILLA_COUNT and anim_id not in custom:
                    raise ProjectError(f"no battle animation {anim_id}")
            anims = {s: a for s, a in anims.items() if a != base["battleAnims"][int(s)]["animId"]}

            stored = {}
            for key in ("name", "description", "promotion", "spriteId", "slowWalking", "defaultPortrait", "attributes"):
                if merged[key] != base[key]:
                    stored[key] = merged[key]
            for group in ("baseStats", "maxStats", "growths", "promoGains"):
                diff = {k: merged[group][k] for k in merged[group] if merged[group][k] != base[group][k]}
                if diff:
                    stored[group] = diff
            if merged["footprint"] != list(base.get("footprint", (1, 1))):
                stored["footprint"] = merged["footprint"]
            if merged["weaponRanks"] != base["weaponRanks"]:
                stored["weaponRanks"] = merged["weaponRanks"]
            if anims:
                stored["battleAnims"] = anims

            if stored:
                overrides[str(class_id)] = stored
            else:
                overrides.pop(str(class_id), None)
            write_json(directory / "classes.json", {"format": 1, "classes": overrides})
            self._touch(directory)
        return _merge_class(base, overrides.get(str(class_id)))

    def delete_class(self, slug, class_id, base_classes):
        by_id = {c["id"]: c for c in base_classes}
        if class_id not in by_id:
            raise NotFound(f"no class {class_id}")
        with self.lock:
            directory = self.path(slug)
            overrides = dict(self._classes_doc(directory))
            overrides.pop(str(class_id), None)
            write_json(directory / "classes.json", {"format": 1, "classes": overrides})
            self._touch(directory)
        return _merge_class(by_id[class_id], None)
