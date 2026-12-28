"""Character catalog overlay per project (projects/<slug>/characters.json).

Mixed into projects.ProjectStore. Every vanilla FE8 character (1..255) can be
edited in-place, and "+ New Character" allocates from the 12 unused SRAM-safe
player slots (47..58 / 0x2F..0x3A) first, then extra spare slots (220..243).
"""
from storage import NotFound, ProjectError, read_json, require_object, write_json

CHARACTER_MIN_ID = 1
CHARACTER_MAX_ID = 255
SPARE_PLAYER_IDS = tuple(range(47, 59))     # 0x2F..0x3A: unused player-range SRAM slots
SPARE_EXTRA_IDS = tuple(range(220, 244))    # 0xDC..0xF3: unused generic enemy slots
SPARE_IDS = SPARE_PLAYER_IDS + SPARE_EXTRA_IDS

BASE_STAT_KEYS = ("hp", "pow", "skl", "spd", "def", "res", "lck", "con")
GROWTH_KEYS = ("hp", "pow", "skl", "spd", "def", "res", "lck")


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


def _merge_character(base, override):
    merged = {
        **base,
        "baseStats": dict(base["baseStats"]),
        "growths": dict(base["growths"]),
        "weaponRanks": list(base["weaponRanks"]),
        "status": "vanilla",
    }
    if not override:
        return merged
    merged["status"] = "new" if override.get("isNew") else "edited"
    for key in ("name", "description", "defaultClass", "portraitId", "affinity", "baseLevel", "attributes"):
        if key in override:
            merged[key] = override[key]
    if "baseStats" in override:
        merged["baseStats"].update(override["baseStats"])
    if "growths" in override:
        merged["growths"].update(override["growths"])
    if "weaponRanks" in override:
        merged["weaponRanks"] = list(override["weaponRanks"])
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
    if "defaultClass" in data:
        patch["defaultClass"] = _int_range(data["defaultClass"], "defaultClass", 1, 127)
    if "portraitId" in data:
        patch["portraitId"] = _int_range(data["portraitId"], "portraitId", 0, 510)
    if "affinity" in data:
        patch["affinity"] = _int_range(data["affinity"], "affinity", 0, 7)
    if "baseLevel" in data:
        patch["baseLevel"] = _int_range(data["baseLevel"], "baseLevel", 1, 20)
    if "attributes" in data:
        patch["attributes"] = _int_range(data["attributes"], "attributes", 0, 0xFFFFFFFF)
    if "baseStats" in data:
        stats = require_object(data["baseStats"])
        unknown = set(stats) - set(BASE_STAT_KEYS)
        if unknown:
            raise ProjectError(f"unknown baseStats fields: {sorted(unknown)}")
        patch["baseStats"] = {k: _int_range(v, f"baseStats.{k}", -30, 60) for k, v in stats.items()}
    if "growths" in data:
        growths = require_object(data["growths"])
        unknown = set(growths) - set(GROWTH_KEYS)
        if unknown:
            raise ProjectError(f"unknown growths fields: {sorted(unknown)}")
        patch["growths"] = {k: _int_range(v, f"growths.{k}", 0, 255) for k, v in growths.items()}
    if "weaponRanks" in data:
        ranks = data["weaponRanks"]
        if not isinstance(ranks, list) or len(ranks) != 8:
            raise ProjectError("weaponRanks must be a list of 8 integers")
        patch["weaponRanks"] = [_int_range(v, f"weaponRanks[{i}]", 0, 255) for i, v in enumerate(ranks)]
    return patch


class CharactersMixin:
    @staticmethod
    def _characters_doc(directory):
        doc = read_json(directory / "characters.json", {"format": 1, "characters": {}})
        chars = doc.get("characters")
        return chars if isinstance(chars, dict) else {}

    def character_catalog(self, slug, base_characters):
        with self.lock:
            directory = self.path(slug)
            overrides = self._characters_doc(directory)
        by_id = {c["id"]: c for c in base_characters}
        result = [_merge_character(c, overrides.get(str(c["id"]))) for c in base_characters]
        used = {int(k) for k in overrides if str(k).isdigit()}
        next_id = next((cid for cid in SPARE_IDS if cid in by_id and cid not in used), None)
        free_player = sum(1 for cid in SPARE_PLAYER_IDS if cid in by_id and cid not in used)
        return {
            "characters": result,
            "nextId": next_id,
            "freePlayerSlots": free_player,
        }

    def create_character(self, slug, data, base_characters):
        require_object(data)
        by_id = {c["id"]: c for c in base_characters}
        with self.lock:
            directory = self.path(slug)
            overrides = dict(self._characters_doc(directory))
            used = {int(k) for k in overrides if str(k).isdigit()}
            req_id = data.get("id")
            if req_id is None:
                cid = next((i for i in SPARE_IDS if i in by_id and i not in used), None)
                if cid is None:
                    raise ProjectError("no free spare character slots remaining")
            else:
                cid = _int_range(req_id, "id", CHARACTER_MIN_ID, CHARACTER_MAX_ID)
                if cid not in by_id:
                    raise NotFound(f"no character slot {cid}")

            patch = _validate_patch({k: v for k, v in data.items() if k not in ("id", "from")})
            patch.setdefault("name", f"Hero {cid}")
            patch.setdefault("description", "A custom playable character.")
            patch.setdefault("defaultClass", 15)  # Mercenary
            patch.setdefault("portraitId", 2)
            patch.setdefault("affinity", 1)
            patch.setdefault("baseLevel", 1)
            patch.setdefault("baseStats", {k: 0 for k in BASE_STAT_KEYS})
            patch.setdefault("growths", {"hp": 75, "pow": 45, "skl": 50, "spd": 50, "def": 30, "res": 20, "lck": 40})
            patch.setdefault("weaponRanks", [71, 0, 0, 0, 0, 0, 0, 0])  # C Swords
            patch["isNew"] = True
            overrides[str(cid)] = patch
            write_json(directory / "characters.json", {"format": 1, "characters": overrides})
            self._touch(directory)
        return _merge_character(by_id[cid], patch)

    def put_character(self, slug, char_id, data, base_characters):
        by_id = {c["id"]: c for c in base_characters}
        if char_id not in by_id:
            raise NotFound(f"no character {char_id}")
        patch = _validate_patch(data)
        base = by_id[char_id]
        with self.lock:
            directory = self.path(slug)
            overrides = dict(self._characters_doc(directory))
            existing = dict(overrides.get(str(char_id), {}))
            is_new = bool(existing.get("isNew"))
            merged = _merge_character(base, existing)
            for k, v in patch.items():
                if k in ("baseStats", "growths"):
                    merged[k].update(v)
                else:
                    merged[k] = v

            # Store only differences from vanilla (unless marked isNew).
            stored = {}
            if is_new:
                stored["isNew"] = True
            for key in ("name", "description", "defaultClass", "portraitId", "affinity", "baseLevel", "attributes"):
                if is_new or merged[key] != base[key]:
                    stored[key] = merged[key]
            for group in ("baseStats", "growths"):
                diff = {k: merged[group][k] for k in merged[group] if is_new or merged[group][k] != base[group][k]}
                if diff:
                    stored[group] = diff
            if is_new or merged["weaponRanks"] != base["weaponRanks"]:
                stored["weaponRanks"] = merged["weaponRanks"]

            if stored:
                overrides[str(char_id)] = stored
            else:
                overrides.pop(str(char_id), None)
            write_json(directory / "characters.json", {"format": 1, "characters": overrides})
            self._touch(directory)
        return _merge_character(base, overrides.get(str(char_id)))

    def delete_character(self, slug, char_id, base_characters):
        by_id = {c["id"]: c for c in base_characters}
        if char_id not in by_id:
            raise NotFound(f"no character {char_id}")
        with self.lock:
            directory = self.path(slug)
            overrides = dict(self._characters_doc(directory))
            overrides.pop(str(char_id), None)
            write_json(directory / "characters.json", {"format": 1, "characters": overrides})
            self._touch(directory)
        return _merge_character(by_id[char_id], None)
