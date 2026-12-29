"""Campaign order / chapter settings and the item overlay over the vanilla catalog.

Mixed into projects.ProjectStore. The Campaign view owns chapter settings and the
opening script; units, waves, triggers and flags stay owned by the Map Editor, so
saving a campaign merges onto the chapter files instead of replacing them.
"""
import re

import rom_assets
from storage import NotFound, ProjectError, check_id, read_json, require_object, write_json

CHAPTER_KINDS = ("playable", "cutscene")
VICTORY_TYPES = ("defeat_all", "defeat_boss", "seize", "survive", "escape")
TEXT_FIELDS = ("title", "objective", "goal")
ENTITY_KEYS = ("units", "waves", "triggers", "flags")
ROM_FEATURES = ("defaultFastConfig", "defaultDetailedForecast", "stationaryMapBattleBanner", "uiPolish", "crashGuards",
                "dangerZone", "supportHearts", "enemyPhaseSkip", "mapHpBars", "growthDisplay",
                "mapBattleStats")

FIRST_NEW_ITEM, LAST_NEW_ITEM = rom_assets.FIRST_FREE_ITEM, 0xFE
ITEM_RANGES = {"weaponType": 255, "might": 255, "hit": 255, "crit": 255, "weight": 255,
               "uses": 255, "minRange": 15, "maxRange": 15, "rank": 255, "price": 65535,
               "wexp": 255, "iconSource": FIRST_NEW_ITEM - 1, "split": 100}
ITEM_FLAGS = ("counter", "rankless")
ITEM_CHOICES = {"aoe": ("single", "line2", "cleave3", "cross", "blast"),
                "element": ("none", *rom_assets.AFFINITIES),
                "saphryn": ("none", "jump", "flight", "artillery")}
ITEM_TEXT = {"name": 30, "description": 200}
ITEM_FIELDS = (*ITEM_TEXT, *ITEM_RANGES, *ITEM_FLAGS, *ITEM_CHOICES)


def is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def check_text(value, label, limit):
    if not (isinstance(value, str) and len(value) <= limit
            and all(c == "\n" or " " <= c <= "~" for c in value)):
        raise ProjectError(f"{label} must be at most {limit} printable ASCII characters")
    return value


def has_entities(doc):
    return bool(doc.get("units", {}).get("player") or doc.get("waves") or doc.get("triggers"))


def vanilla_item(record):
    """Editable fields of a base-ROM item, with the default mechanics profile."""
    return {**{k: record[k] for k in (
        "name", "description", "weaponType", "might", "hit", "crit", "weight", "uses",
        "minRange", "maxRange", "rank", "price", "wexp")},
        "iconSource": record["id"], "counter": record["isWeapon"], "rankless": False,
        "aoe": "single", "element": "none", "split": 0, "saphryn": "none"}


def check_item(fields):
    for key, value in fields.items():
        if key in ITEM_TEXT:
            check_text(value, key, ITEM_TEXT[key])
            if key == "name" and not value.strip():
                raise ProjectError("name is required")
        elif key in ITEM_RANGES:
            low = 1 if key == "iconSource" else 0
            if not (is_int(value) and low <= value <= ITEM_RANGES[key]):
                raise ProjectError(f"{key} must be {low}..{ITEM_RANGES[key]}")
        elif key in ITEM_FLAGS:
            if not isinstance(value, bool):
                raise ProjectError(f"{key} must be true or false")
        elif key in ITEM_CHOICES:
            if value not in ITEM_CHOICES[key]:
                raise ProjectError(f"{key} must be one of {', '.join(ITEM_CHOICES[key])}")
        else:
            raise ProjectError(f"unknown item field {key!r}")
    low, high = fields.get("minRange", 0), fields.get("maxRange", 15)
    if low > high and (low, high) != (1, 0):  # 1..0 is FE8's "1-Mag/2" staff range
        raise ProjectError("minRange cannot exceed maxRange")


class CampaignMixin:
    # ---------- Campaign ----------

    def get_campaign(self, slug):
        with self.lock:
            directory = self.path(slug)
            campaign = read_json(directory / "campaign.json")
            strings = read_json(directory / "text.json", {}).get("strings", {})
            chapters = []
            for key in campaign.get("chapters", []):
                path = directory / "chapters" / f"{check_id(key)}.json"
                if path.is_file():
                    chapters.append(self._chapter_view(key, read_json(path), strings))
            raw_features = campaign.get("features") or {}
            features = {k: bool(raw_features.get(k, False)) for k in ROM_FEATURES}
            return {"name": campaign.get("name", slug), "chapters": chapters, "features": features}

    @staticmethod
    def _chapter_view(key, doc, strings):
        view = {"id": key, "kind": doc.get("kind", "playable")}
        for field in TEXT_FIELDS:
            entry = strings.get(doc.get("metadata", {}).get(field))
            view[field] = entry["text"] if entry else doc.get(field, "")
        mapped = doc.get("map")
        view.update({
            "map": mapped if isinstance(mapped, str) else None,
            "bgm": doc.get("bgm", 0), "fog": doc.get("fog", False),
            "prepScreen": doc.get("prepScreen", False), "saveScreen": doc.get("saveScreen", False),
            "victory": doc.get("victory", {}).get("type", "defeat_all"),
            "next": doc.get("next"), "branches": doc.get("branches", []),
            "openingScript": doc.get("openingScript") or None,
            "rpgscript": doc.get("rpgscript") or None,
            "opening": doc.get("scripts", {}).get("opening", [])})
        return view

    def _check_chapter(self, slug, view, ids):
        key = view["id"]
        kind = view.get("kind", "playable")
        if kind not in CHAPTER_KINDS:
            raise ProjectError(f"{key}: kind must be playable or cutscene")
        for field in TEXT_FIELDS:
            check_text(view.get(field, ""), f"{key}: {field}", 80)
        if not (is_int(view.get("bgm", 0)) and 0 <= view.get("bgm", 0) <= 0x3FF):
            raise ProjectError(f"{key}: bgm must be a song id 0..1023")
        if not all(isinstance(view.get(f, False), bool) for f in ("fog", "prepScreen", "saveScreen")):
            raise ProjectError(f"{key}: fog, prepScreen and saveScreen must be true or false")
        if view.get("victory", "defeat_all") not in VICTORY_TYPES:
            raise ProjectError(f"{key}: unknown victory condition")
        if view.get("next") not in (None, "end", *ids):
            raise ProjectError(f"{key}: next chapter {view['next']!r} does not exist")
        branches = view.get("branches", [])
        if not (isinstance(branches, list) and all(
                isinstance(b, dict) and isinstance(b.get("flag"), str)
                and 1 <= len(b["flag"].strip()) <= 32 and b.get("next") in ids for b in branches)):
            raise ProjectError(f"{key}: each route branch needs a flag and an existing chapter")
        opening_script = view.get("openingScript")
        if opening_script is not None and not (isinstance(opening_script, str) and len(opening_script.strip()) <= 64):
            raise ProjectError(f"{key}: openingScript must be a script function name or null")
        opening = view.get("opening", [])
        if not (isinstance(opening, list) and all(isinstance(s, dict) for s in opening)):
            raise ProjectError(f"{key}: opening script must be a list of steps")
        mapped = view.get("map")
        if kind == "playable" and mapped is not None:
            try:
                self.get_document(slug, "maps", str(mapped))
            except NotFound:
                raise ProjectError(f"{key}: no map {mapped!r}")

    def put_campaign(self, slug, data):
        """Replace the ordered chapter list; chapters left out are deleted."""
        views = require_object(data).get("chapters")
        if not (isinstance(views, list) and all(
                isinstance(v, dict) and isinstance(v.get("id"), str) for v in views)):
            raise ProjectError("body needs a list of chapters with ids")
        ids = [check_id(v["id"]) for v in views]
        if len(set(ids)) != len(ids):
            raise ProjectError("duplicate chapter id")
        raw_features = data.get("features")
        if raw_features is not None:
            if not isinstance(raw_features, dict):
                raise ProjectError("features must be an object")
            for fkey, fval in raw_features.items():
                if fkey not in ROM_FEATURES:
                    raise ProjectError(f"unknown feature {fkey!r}")
                if not isinstance(fval, bool):
                    raise ProjectError(f"feature {fkey!r} must be true or false")
        with self.lock:
            directory = self.path(slug)
            for view in views:
                self._check_chapter(slug, view, ids)
            campaign = read_json(directory / "campaign.json")
            text = read_json(directory / "text.json", {"format": 1, "strings": {}, "dialogue": {}})
            old = {}
            prev_ids = [v["previousId"] for v in views if isinstance(v.get("previousId"), str) and v["previousId"]]
            for key in {*campaign.get("chapters", []), *ids, *prev_ids}:
                path = directory / "chapters" / f"{check_id(key)}.json"
                if path.is_file():
                    old[key] = read_json(path)
            docs = {
                v["id"]: self._merge_chapter(
                    v, old.get(v["id"]) or old.get(v.get("previousId")), text.get("strings", {})
                )
                for v in views
            }
            self._move_entities(slug, directory, old, docs)
            self._assign_rom_slots(slug, directory, docs, text.setdefault("strings", {}))
            for key, doc in docs.items():
                write_json(directory / "chapters" / f"{key}.json", doc)
            for key in old:
                if key not in docs:
                    (directory / "chapters" / f"{key}.json").unlink()
            write_json(directory / "text.json", text)
            next_campaign = {**campaign, "chapters": ids}
            if raw_features is not None:
                enabled = {k: True for k in ROM_FEATURES if raw_features.get(k)}
                if enabled:
                    next_campaign["features"] = enabled
                else:
                    next_campaign.pop("features", None)
            write_json(directory / "campaign.json", next_campaign)
            self._touch(directory)
            return self.get_campaign(slug)

    @staticmethod
    def _merge_chapter(view, existing, strings):
        doc = {**(existing or {}), "format": 1, "id": view["id"]}
        doc["kind"] = view.get("kind", "playable")
        for field in TEXT_FIELDS:
            doc[field] = view.get(field, "")
            entry = strings.get(doc.get("metadata", {}).get(field))
            if entry:  # the build reads the chapter's strings from text.json
                entry["text"] = doc[field]
        for field, default in (("bgm", 0), ("fog", False), ("saveScreen", False), ("next", None)):
            doc[field] = view.get(field, default)
        doc["branches"] = [{"flag": b["flag"].strip(), "next": b["next"]} for b in view.get("branches", [])]
        opening_script = (view.get("openingScript") or "").strip() or None
        if opening_script:
            doc["openingScript"] = opening_script
        else:
            doc.pop("openingScript", None)
        rpgscript = (view.get("rpgscript") or "").strip() or None
        if rpgscript:
            doc["rpgscript"] = rpgscript
        else:
            doc.pop("rpgscript", None)
        opening = view.get("opening", [])
        if opening or "opening" in doc.get("scripts", {}):
            doc["scripts"] = {**doc.get("scripts", {}), "opening": opening}
        if doc["kind"] == "cutscene":
            doc.pop("map", None)
            doc["prepScreen"] = False
        else:
            doc["prepScreen"] = view.get("prepScreen", False)
            doc["victory"] = {**doc.get("victory", {}), "type": view.get("victory", "defeat_all")}
            if view.get("map"):
                doc["map"] = view["map"]
            else:
                doc.pop("map", None)
        return doc

    def _assign_rom_slots(self, slug, directory, docs, strings):
        """Auto-assign a free FE8 rom_chapter slot + metadata/scripts to new playable chapters."""
        import struct
        try:
            rom_path = rom_assets.base_rom_path()
            rom_data = rom_path.read_bytes()
        except Exception:
            return
        used_slots = {d["rom_chapter"] for d in docs.values() if isinstance(d.get("rom_chapter"), int)}
        msg_to_key = {entry["msg"]: k for k, entry in strings.items() if isinstance(entry, dict) and "msg" in entry}
        CHAPTER_TABLE, CHAPTER_SIZE, CHAPTER_COUNT = 0x8B0890, 0x94, 79

        for key, doc in docs.items():
            if doc.get("kind") == "cutscene" or isinstance(doc.get("rom_chapter"), int):
                continue
            map_id = doc.get("map")
            if not isinstance(map_id, str):
                continue
            try:
                map_doc = self.get_document(slug, "maps", map_id)
            except NotFound:
                continue
            ts = map_doc.get("tileset") or {}
            want = (ts.get("obj1"), ts.get("obj2"), ts.get("palette"), ts.get("config"))
            chosen = None
            for slot in range(CHAPTER_COUNT):
                if slot in used_slots:
                    continue
                rec = CHAPTER_TABLE + slot * CHAPTER_SIZE
                # Custom tilesets (virtual ids from 1000) patch the slot, so any one will do.
                if not (isinstance(want[0], int) and want[0] >= 1000) and tuple(rom_data[rec + 4:rec + 8]) != want:
                    continue
                t_msg = struct.unpack_from("<H", rom_data, rec + 0x70)[0]
                o_msg = struct.unpack_from("<H", rom_data, rec + 0x88)[0]
                g_msg = struct.unpack_from("<H", rom_data, rec + 0x8A)[0]
                if t_msg == 0 or o_msg == 0 or g_msg == 0:
                    continue
                if t_msg in msg_to_key:
                    continue
                chosen = (slot, t_msg, o_msg, g_msg)
                break
            if chosen is None:
                continue
            slot, t_msg, o_msg, g_msg = chosen
            used_slots.add(slot)
            doc["rom_chapter"] = slot
            meta = {}
            for field, msg_id, fallback in (
                ("title", t_msg, doc.get("title") or key.upper()),
                ("objective", o_msg, doc.get("objective") or "Defeat all enemies"),
                ("goal", g_msg, doc.get("goal") or "Rout"),
            ):
                if msg_id in msg_to_key:
                    meta[field] = msg_to_key[msg_id]
                else:
                    skey = f"{key}_{field}"
                    strings[skey] = {"msg": msg_id, "text": fallback}
                    msg_to_key[msg_id] = skey
                    meta[field] = skey
            doc["metadata"] = meta
            if not doc.get("flags"):
                doc["flags"] = {"started": 8}
            victory = doc.setdefault("victory", {"type": "defeat_all"})
            victory.setdefault("requires_flag", next(iter(doc["flags"])))
            victory.setdefault("script", "victory")
            scripts = doc.setdefault("scripts", {})
            if not scripts.get("opening"):
                steps = []
                if doc.get("units", {}).get("player"):
                    steps.append({"load": "player"})
                for wname, wlist in (doc.get("waves") or {}).items():
                    if wlist:
                        steps.append({"load": wname})
                steps.append({"set_flag": victory["requires_flag"]})
                scripts["opening"] = steps
            scripts.setdefault("victory", [{"return_to_title": True}])

    def _move_entities(self, slug, directory, old, docs):
        """Keep units/waves/triggers with their map when chapters gain or lose it.

        They live in the chapter that uses a map, otherwise in the map file.
        """
        def map_of(doc):
            value = (doc or {}).get("map")
            return value if isinstance(value, str) else None

        for key, before in old.items():  # release
            mapped = map_of(before)
            if not mapped or map_of(docs.get(key)) == mapped:
                continue
            if has_entities(before):
                try:
                    game_map = self.get_document(slug, "maps", mapped)
                except NotFound:
                    continue
                game_map.update({k: before[k] for k in ENTITY_KEYS if k in before})
                scripts = {k: v for k, v in before.get("scripts", {}).items() if k != "opening"}
                if scripts:
                    game_map["scripts"] = {**game_map.get("scripts", {}), **scripts}
                write_json(directory / "maps" / f"{mapped}.json", game_map)
            for entity in ENTITY_KEYS:
                if key in docs:
                    docs[key].pop(entity, None)

        for key, doc in docs.items():  # adopt
            mapped = map_of(doc)
            path = directory / "maps" / f"{mapped}.json"
            if not mapped or map_of(old.get(key)) == mapped or has_entities(doc) or not path.is_file():
                continue
            if any(k != key and map_of(other) == mapped for k, other in docs.items()):
                continue
            game_map = read_json(path)
            if not has_entities(game_map):
                continue
            for entity in ENTITY_KEYS:
                if entity in game_map:
                    doc[entity] = game_map.pop(entity)
            scripts = game_map.pop("scripts", {})
            if scripts:
                doc["scripts"] = {**scripts, **doc.get("scripts", {})}
            write_json(path, game_map)

    # ---------- Items ----------

    def _item_entries(self, directory):
        return read_json(directory / "items.json", {}).get("items", {})

    def item_catalog(self, slug, base):
        """Every vanilla item with the project's overrides, then the net-new items."""
        with self.lock:
            entries = self._item_entries(self.path(slug))
        by_id = {}
        for key, entry in entries.items():
            # Several keys may alias one id; the one carrying edits wins.
            if entry.get("id") not in by_id or set(entry) - {"id"}:
                by_id[entry.get("id")] = (key, entry)
        result = []
        for record in base:
            key, entry = by_id.get(record["id"], (None, {}))
            changes = {k: v for k, v in entry.items() if k in ITEM_FIELDS}
            result.append({"id": record["id"], "key": key, **vanilla_item(record), **changes,
                           "status": "edited" if changes else "vanilla"})
        base_ids = {r["id"] for r in base}
        for item_id, (key, entry) in sorted(by_id.items(), key=lambda pair: pair[0]):
            if item_id not in base_ids:
                result.append({**entry, "id": item_id, "key": key, "status": "new"})
        free = [i for i in range(FIRST_NEW_ITEM, LAST_NEW_ITEM + 1) if i not in by_id]
        return {"items": result, "freeSlots": len(free), "nextId": free[0] if free else None}

    @staticmethod
    def _item_key(name, entries):
        base = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:40] or "item"
        key, number = base, 1
        while key in entries:
            number += 1
            key = f"{base}_{number}"
        return key

    def _save_items(self, directory, entries):
        write_json(directory / "items.json", {"format": 1, "items": entries})
        self._touch(directory)

    def create_item(self, slug, data, base):
        """Allocate the lowest free id; fields default to those of `template`."""
        fields = {k: v for k, v in require_object(data).items() if k != "template"}
        template = next((r for r in base if r["id"] == data.get("template", 1)), None)
        if template is None:
            raise ProjectError("template must be a vanilla item id")
        item = {**vanilla_item(template), "name": "New Item", **fields}
        check_item(item)
        with self.lock:
            directory = self.path(slug)
            item_id = self.item_catalog(slug, base)["nextId"]
            if item_id is None:
                raise ProjectError("no free item slots left (0xBD..0xFE are all used)")
            entries = self._item_entries(directory)
            key = self._item_key(item["name"], entries)
            entries[key] = {"id": item_id, **item}
            self._save_items(directory, entries)
            return {"id": item_id, "key": key, **item, "status": "new"}

    def put_item(self, slug, item_id, data, base):
        fields = {k: v for k, v in require_object(data).items() if k not in ("id", "key", "status")}
        check_item(fields)
        record = next((r for r in base if r["id"] == item_id), None)
        with self.lock:
            directory = self.path(slug)
            entries = self._item_entries(directory)
            current = next((i for i in self.item_catalog(slug, base)["items"] if i["id"] == item_id), None)
            if current is None:
                raise NotFound(f"no item {item_id}")
            merged = {**{k: v for k, v in current.items() if k in ITEM_FIELDS}, **fields}
            check_item(merged)
            keys = [k for k, e in entries.items() if e.get("id") == item_id]
            key = current["key"] or self._item_key(merged["name"], entries)
            if record:  # store only what differs from the base ROM
                vanilla = vanilla_item(record)
                merged = {k: v for k, v in merged.items() if v != vanilla[k]}
            for other in keys:
                entries[other] = {"id": item_id}
            entries[key] = {"id": item_id, **merged}
            self._save_items(directory, entries)
            return next(i for i in self.item_catalog(slug, base)["items"] if i["id"] == item_id)

    def delete_item(self, slug, item_id, base):
        """Reset a vanilla item to the base ROM, or delete a net-new one."""
        vanilla = any(r["id"] == item_id for r in base)
        with self.lock:
            directory = self.path(slug)
            entries = self._item_entries(directory)
            keys = [k for k, e in entries.items() if e.get("id") == item_id]
            if not keys and not vanilla:
                raise NotFound(f"no item {item_id}")
            units = read_json(directory / "units.json", {}).get("units", {})
            used = {key: name for name, unit in units.items() for key in unit.get("items", [])}
            for key in keys:
                if key in used and vanilla:  # units still refer to it: keep a bare alias
                    entries[key] = {"id": item_id}
                elif key in used:
                    raise ProjectError(f"unit {used[key]!r} still carries {key!r}")
                else:
                    del entries[key]
            self._save_items(directory, entries)
            return {"reset" if vanilla else "deleted": item_id}
