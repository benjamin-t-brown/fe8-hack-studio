#!/usr/bin/env python3
"""API tests: python server/test_server.py (needs the clean FE8 US ROM, see FE8_US_ROM)."""
import hashlib
import http.client
import base64
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zlib
from pathlib import Path
from unittest import mock

SERVER = Path(__file__).resolve().parent
sys.path.insert(0, str(SERVER))
import app  # noqa: E402
import build_rom  # noqa: E402
import test_rom  # noqa: E402
import campaign as campaign_module  # noqa: E402
import campaign  # noqa: E402
import fe8_banim  # noqa: E402
import fe8_effects  # noqa: E402
import fe8_gfx  # noqa: E402
import fe8_tileanim  # noqa: E402
import projects  # noqa: E402
import rom_assets  # noqa: E402


class ServerTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.start()

    def start(self):
        server = app.make_server(0, self.dir)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.server = server

        def stop():
            server.shutdown()
            server.server_close()
            thread.join(5)

        self.addCleanup(stop)

    def request(self, method, path, body=None, headers=None):
        connection = http.client.HTTPConnection(*self.server.server_address, timeout=60)
        try:
            if headers is None:
                headers = {"Content-Type": "application/json"}
            payload = None if body is None else json.dumps(body)
            connection.request(method, path, payload, headers)
            response = connection.getresponse()
            data = response.read()
            if response.headers["Content-Type"] == "application/json":
                data = json.loads(data)
            return response.status, data
        finally:
            connection.close()

    def ok(self, method, path, body=None, status=200):
        got, data = self.request(method, path, body)
        self.assertEqual(got, status, f"{method} {path}: {data}")
        return data

    def assert_png(self, path, size):
        """Fetch a PNG and check its header, size and that it actually has a picture."""
        data = self.ok("GET", path)
        self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n", path)
        self.assertEqual(data[12:16], b"IHDR", path)
        width, height, rgba = fe8_gfx.decode_png(data)
        self.assertEqual((width, height), size, path)
        pixels = [bytes(rgba[at:at + 4]) for at in range(0, len(rgba), 4)]
        visible = {p for p in pixels if p[3]}
        self.assertGreater(len(visible), 2, f"{path} is blank")
        return data

    def test_project_crud(self):
        self.assertEqual(self.ok("GET", "/api/projects"), [])
        vanilla = self.ok("POST", "/api/projects", {"name": "My Campaign"}, 201)
        self.assertEqual((vanilla["slug"], vanilla["chapters"], vanilla["maps"]), ("my-campaign", 0, 0))
        starter = self.ok("POST", "/api/projects", {"name": "My Campaign", "template": "starter"}, 201)
        self.assertEqual((starter["slug"], starter["chapters"], starter["maps"]), ("my-campaign-2", 1, 1))

        copy = self.ok("POST", "/api/projects/my-campaign-2/duplicate", {}, 201)
        self.assertEqual((copy["name"], copy["chapters"]), ("My Campaign (Copy)", 1))
        self.assertEqual(len(self.ok("GET", "/api/projects")), 3)

        self.ok("DELETE", "/api/projects/my-campaign-2")
        self.ok("GET", "/api/projects/my-campaign-2", status=404)
        self.ok("DELETE", "/api/projects/my-campaign-2", status=404)
        self.assertEqual({p["slug"] for p in self.ok("GET", "/api/projects")},
                         {"my-campaign", copy["slug"]})

    def test_bad_requests(self):
        self.ok("POST", "/api/projects", {"name": "  "}, 400)
        self.ok("POST", "/api/projects", {"name": "x", "template": "nope"}, 400)
        self.ok("POST", "/api/projects", [], 400)
        self.ok("DELETE", "/api/projects/..", status=400)
        self.ok("GET", "/api/nothing", status=404)
        self.assertEqual(self.request("POST", "/api/projects", {"name": "x"},
                                      {"Content-Type": "text/plain"})[0], 415)
        self.assertEqual(self.request("GET", "/api/projects", headers={"Host": "evil.example"})[0], 403)
        self.assertEqual(self.ok("GET", "/api/projects"), [])

    def test_state_and_folders_persist(self):
        self.ok("POST", "/api/projects", {"name": "P"}, 201)
        self.assertEqual(self.ok("GET", "/api/projects/p/state")["activeApp"], "projects")
        state = {"activeApp": "map", "chapter": "ch01", "map": "ch01", "floor": 1,
                 "zoom": 3, "pan": {"x": 12, "y": -4}, "tool": "fill"}
        self.ok("PUT", "/api/projects/p/state", state)

        folders = {"maps": [
            {"id": "d1", "name": "Act 1", "kind": "folder", "parentId": None},
            {"id": "m1", "name": "Road", "kind": "asset", "parentId": "d1"}]}
        self.ok("PUT", "/api/projects/p/folders", folders)
        self.ok("PUT", "/api/projects/p/folders", {"portraits": [
            {"id": "d2", "name": "Heroes", "kind": "folder", "parentId": None}]})

        self.start()  # a fresh server over the same directory
        self.assertEqual(self.ok("GET", "/api/projects/p/state"), state)
        stored = self.ok("GET", "/api/projects/p/folders")
        self.assertEqual(set(stored), {"maps", "scripts", "items", "units", "portraits", "sprites"})
        self.assertEqual(stored["maps"], folders["maps"])
        self.assertEqual(stored["portraits"][0]["name"], "Heroes")

        cycle = [{"id": "a", "name": "a", "kind": "folder", "parentId": "a"}]
        self.ok("PUT", "/api/projects/p/folders", {"maps": cycle}, 400)
        self.ok("PUT", "/api/projects/p/folders", {"bogus": []}, 400)
        self.assertEqual(self.ok("GET", "/api/projects/p/folders")["maps"], folders["maps"])

    def test_chapters_maps_catalog(self):
        self.ok("POST", "/api/projects", {"name": "S", "template": "starter"}, 201)
        chapter = self.ok("GET", "/api/projects/s/chapters/ch01")
        self.assertEqual(chapter["map"], "ch01")
        game_map = self.ok("GET", "/api/projects/s/maps/ch01")
        self.assertEqual((game_map["width"], game_map["height"]), (15, 12))
        self.ok("PUT", "/api/projects/s/maps/m2", {**game_map, "id": "m2"})
        self.ok("PUT", "/api/projects/s/maps/m2", game_map, 400)  # id mismatch
        self.ok("PUT", "/api/projects/s/chapters/ch02", {"map": "m2"})
        self.assertEqual(self.ok("GET", "/api/projects/s")["chapters"], 2)
        self.ok("GET", "/api/projects/s/maps/none", status=404)

        catalog = self.ok("GET", "/api/projects/s/catalog")
        items = {i["id"]: i for i in catalog["items"]}
        self.assertEqual((items[9]["name"], items[9]["key"]), ("Rapier", "rapier"))
        self.assertEqual(catalog["characters"][0]["name"], "Eirika")
        self.assertIn("eirika", [u["key"] for u in catalog["units"]])
        self.assertEqual([m["id"] for m in catalog["maps"] if m["source"] == "project"], ["ch01", "m2"])
        self.assertGreaterEqual(len([m for m in catalog["maps"] if m["source"] == "base"]), 40)
        self.assertGreater(len(catalog["sprites"]), 100)

        # Vanilla template pre-populates all vanilla Sacred Stones maps in the folder tree
        self.ok("POST", "/api/projects", {"name": "Vanilla Game", "template": "vanilla"}, 201)
        vfolders = self.ok("GET", "/api/projects/vanilla-game/folders")
        self.assertTrue(any(n["id"] == "fe8_ch00" for n in vfolders["maps"]))
        prologue = self.ok("GET", "/api/projects/vanilla-game/maps/fe8_ch00")
        self.assertEqual((prologue["width"], prologue["height"]), (15, 10))

    def test_starter_project_builds(self):
        self.ok("POST", "/api/projects", {"name": "S", "template": "starter"}, 201)
        out = self.dir / "out"
        result = subprocess.run(
            [sys.executable, str(SERVER.parent / "tools" / "build_rom.py"),
             "--base-rom", rom_assets.base_rom_path(), "--project", str(self.dir / "s"),
             "--out", str(out)], capture_output=True, text=True, timeout=300)
        self.assertEqual(result.returncode, 0, result.stderr)
        shutil.rmtree(out)

    def test_autotile_brushes(self):
        brushes = {b["id"]: b for b in self.ok("GET", "/api/tilesets/1/brushes")}
        self.assertEqual(set(brushes), {"plains", "road", "river", "forest", "mountain"})
        terrain = self.ok("GET", "/api/tilesets")[0]["terrain"]
        for brush in brushes.values():
            self.assertEqual(len(brush["tiles"]), 16, brush["id"])
            for tile in brush["tiles"]:
                self.assertIn(terrain[tile >> 2], brush["paints"], brush["id"])
        self.assertEqual(len(set(brushes["plains"]["tiles"])), 1)
        # Horizontal, vertical and crossroad pieces are different tiles.
        for name in ("road", "river"):
            self.assertEqual(len({brushes[name]["tiles"][m] for m in (5, 10, 3)}), 3, name)
        self.assertEqual(self.ok("GET", "/api/terrain")[2], "Road")
        self.ok("GET", "/api/tilesets/999/brushes", status=404)

    def test_autotile_resolver(self):
        """Run studio/src/autotile.ts with Node against synthetic brush tables."""
        node = shutil.which("node")
        self.assertIsNotNone(node, "node is required for the auto-tile test")
        source = (SERVER.parent / "studio" / "src" / "autotile.ts").as_uri()
        script = """
import assert from "node:assert/strict";
const t = await import(%s);
// Tile value = terrain * 100 + mask; plains is terrain 1, road 2, river 3.
const brush = (id, terrain) => ({ id, name: id, paints: [terrain], joins: [terrain],
  tiles: Array.from({ length: 16 }, (_, mask) => terrain * 100 + mask) });
const brushes = [brush("plains", 1), brush("road", 2), brush("river", 3)];
const [plains, road, river] = brushes;
const terrainOf = (tile) => Math.floor(tile / 100);
const grid = { width: 5, height: 5, tiles: Array(25).fill(115) };
const at = (x, y) => grid.tiles[y * 5 + x];
const paint = (b, ...cells) => t.paintTerrain(grid, cells, b, brushes, terrainOf);

paint(road, [2, 2]);
assert.equal(at(2, 2), 200);                       // isolated
paint(road, [1, 2]);
assert.equal(at(1, 2), 200 + t.EAST);
assert.equal(at(2, 2), 200 + t.WEST);              // neighbour re-resolved
paint(road, [3, 2]);
paint(road, [2, 1]);
paint(road, [2, 3]);
assert.equal(at(2, 2), 200 + 15);                  // four-way junction
assert.equal(at(2, 1), 200 + t.SOUTH);
paint(river, [2, 1]);                              // overwrite breaks the junction
assert.equal(at(2, 2), 200 + 15 - t.NORTH);
assert.equal(at(2, 1), 300);
paint(road, [0, 0]);
assert.equal(at(0, 0), 200 + t.NORTH + t.WEST);    // map edge counts as joined

// Unrelated hand-placed tiles next to a paint keep their value.
grid.tiles[4 * 5 + 4] = 207;
paint(plains, [4, 3]);
assert.equal(at(4, 4), 207);

// A rectangle resolves its interior, edges and corners.
grid.tiles.fill(115);
paint(road, [1, 1], [2, 1], [3, 1], [1, 2], [2, 2], [3, 2], [1, 3], [2, 3], [3, 3]);
assert.equal(at(2, 2), 215);
assert.equal(at(1, 1), 200 + t.EAST + t.SOUTH);
assert.equal(t.floodRegion(grid, 2, 2, terrainOf).length, 9);
assert.equal(t.floodRegion(grid, 0, 0, terrainOf).length, 16);

// Legend round trip keeps existing characters and survives more than 62 tiles.
const big = { width: 20, height: 10, tiles: Array.from({ length: 200 }, (_, i) => i * 4) };
const encoded = t.encodeGrid(big, { R: 8 });
assert.equal(encoded.legend.R, 8);
assert.equal(Object.keys(encoded.legend).length, 200);
assert.deepEqual(t.decodeGrid(encoded), big);
const grown = t.resizeGrid(big, 21, 11, 4);
assert.equal(grown.tiles.length, 231);
assert.equal(grown.tiles[20], 4);
assert.equal(grown.tiles[21], 80);
""" % json.dumps(source)
        path = self.dir / "autotile_test.mjs"
        path.write_text(script, encoding="utf-8")
        result = subprocess.run([node, "--experimental-strip-types", str(path)],
                                capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_edit_save_build_round_trip(self):
        self.ok("POST", "/api/projects", {"name": "S", "template": "starter"}, 201)
        base = "/api/projects/s"
        game_map = self.ok("GET", f"{base}/maps/ch01")
        game_map["name"] = "Edited Road"
        game_map["legend"]["\u00c0"] = 2880
        game_map["rows"] = [row + "." for row in game_map["rows"]]
        game_map["rows"][0] = "\u00c0" + game_map["rows"][0][1:]
        game_map["width"] += 1
        game_map["floors"] = [{"name": "Crypt", "width": 15, "height": 10,
                               "legend": {".": 396}, "rows": ["." * 15] * 10}]
        game_map["teleporters"] = [{"a": {"floor": 0, "x": 1, "y": 1}, "b": {"floor": 1, "x": 2, "y": 2}}]
        self.ok("PUT", f"{base}/maps/ch01", game_map)

        units = self.ok("GET", f"{base}/units")
        units["units"]["extra"] = {"character": 128, "class": 63, "level": 2, "items": []}
        self.ok("PUT", f"{base}/units", units)
        chapter = self.ok("GET", f"{base}/chapters/ch01")
        chapter["waves"]["ambush"].append({"unit": "extra", "x": 15, "y": 8})
        self.ok("PUT", f"{base}/chapters/ch01", chapter)

        self.start()  # everything came from disk
        stored = self.ok("GET", f"{base}/maps/ch01")
        self.assertEqual(stored, game_map)
        built = self.ok("POST", f"{base}/build", {})
        self.assertEqual(built["chapters"], ["ch01"])
        hooks = json.loads((self.dir / "s" / "build" / "hooks.json").read_text(encoding="utf-8"))
        self.assertEqual(hooks["chapters"]["ch01"]["unit_groups"]["ambush"]["count"], 4)
        rom = (self.dir / "s" / "build" / "MyHack.gba").read_bytes()
        layout = build_rom.lz77_decompress(rom, hooks["chapters"]["ch01"]["map"] - build_rom.GBA)
        self.assertEqual((layout[0], layout[1]), (16, 12))
        self.assertEqual(struct.unpack_from("<H", layout, 2)[0], 2880)

        chapter["waves"]["ambush"][0]["unit"] = "nobody"
        self.ok("PUT", f"{base}/chapters/ch01", chapter)
        self.assertIn("nobody", self.ok("POST", f"{base}/build", {}, 400)["error"])

    def test_campaign(self):
        self.ok("POST", "/api/projects", {"name": "S", "template": "starter"}, 201)
        base = "/api/projects/s"
        campaign = self.ok("GET", f"{base}/campaign")
        first = campaign["chapters"][0]
        self.assertEqual((first["id"], first["kind"], first["map"]), ("ch01", "playable", "ch01"))
        self.assertTrue(first["title"])
        before = self.ok("GET", f"{base}/chapters/ch01")
        intro = {"id": "ch02", "kind": "cutscene", "title": "Intro", "saveScreen": True,
                 "next": "ch01", "opening": [{"say": "ch01_opening"}]}
        first.update(title="Renamed Road", fog=True, prepScreen=True, bgm=7,
                     branches=[{"flag": "spared", "next": "ch02"}])
        saved = self.ok("PUT", f"{base}/campaign", {"chapters": [intro, first]})
        self.assertEqual([c["id"] for c in saved["chapters"]], ["ch02", "ch01"])

        self.start()  # everything came from disk
        stored = self.ok("GET", f"{base}/campaign")
        self.assertEqual(stored, saved)
        self.assertEqual((stored["chapters"][0]["saveScreen"], stored["chapters"][0]["map"]), (True, None))
        after = self.ok("GET", f"{base}/chapters/ch01")
        for key in ("units", "waves", "triggers", "flags", "scripts", "rom_chapter", "metadata"):
            self.assertEqual(after[key], before[key], key)
        built = self.ok("POST", f"{base}/build", {})
        self.assertEqual(built["chapters"], ["ch01"])  # the cutscene is skipped

        for bad in ({"next": "nope"}, {"map": "missing"}, {"kind": "x"}, {"bgm": -1},
                    {"title": "caf\u00e9"}, {"branches": [{"flag": "", "next": "ch01"}]}):
            self.ok("PUT", f"{base}/campaign", {"chapters": [{**first, "next": None, "branches": [], **bad}]}, 400)
        self.assertEqual(self.ok("GET", f"{base}/campaign"), saved)

        # Units follow the map: released to the map file, adopted by the next chapter.
        loose = {**first, "map": None, "next": None, "branches": []}
        self.ok("PUT", f"{base}/campaign", {"chapters": [loose]})
        self.ok("GET", f"{base}/chapters/ch02", status=404)
        self.assertEqual(self.ok("GET", f"{base}/maps/ch01")["waves"], before["waves"])
        self.assertNotIn("waves", self.ok("GET", f"{base}/chapters/ch01"))
        self.ok("PUT", f"{base}/campaign", {"chapters": [{**loose, "map": "ch01"}]})
        self.assertEqual(self.ok("GET", f"{base}/chapters/ch01")["waves"], before["waves"])
        self.assertNotIn("waves", self.ok("GET", f"{base}/maps/ch01"))

        # A vanilla map can be assigned without copying it into the project.
        self.ok("PUT", f"{base}/campaign", {"chapters": [{"id": "ch09", "map": "fe8_ch00"}]})
        self.assertEqual(self.ok("GET", f"{base}/campaign")["chapters"][0]["map"], "fe8_ch00")

    def test_items(self):
        self.ok("POST", "/api/projects", {"name": "S", "template": "starter"}, 201)
        base = "/api/projects/s"
        catalog = self.ok("GET", f"{base}/item-catalog")
        self.assertEqual((len(catalog["items"]), catalog["freeSlots"], catalog["nextId"]), (188, 66, 0xBD))
        items = {i["id"]: i for i in catalog["items"]}
        rapier = items[9]
        self.assertEqual((rapier["name"], rapier["status"], rapier["might"], rapier["hit"], rapier["uses"]),
                         ("Rapier", "vanilla", 7, 95, 40))
        self.assertEqual((items[1]["minRange"], items[1]["maxRange"], items[1]["counter"]), (1, 1, True))
        self.assertTrue(items[1]["description"] is not None)

        edited = self.ok("PUT", f"{base}/items/9", {"might": 12, "element": "fire", "split": 50})
        self.assertEqual((edited["status"], edited["might"], edited["key"]), ("edited", 12, "rapier"))
        stored = self.ok("GET", f"{base}/items")["items"]["rapier"]
        self.assertEqual(stored, {"id": 9, "might": 12, "element": "fire", "split": 50})
        for bad in ({"might": 999}, {"aoe": "x"}, {"bogus": 1}, {"minRange": 9}, {"counter": 1}):
            self.ok("PUT", f"{base}/items/9", bad, 400)
        self.ok("DELETE", f"{base}/items/9")  # Eirika carries it, so the alias stays
        self.assertEqual(self.ok("GET", f"{base}/items")["items"]["rapier"], {"id": 9})

        first = self.ok("POST", f"{base}/items", {"name": "Ember Halberd", "template": 20}, 201)
        second = self.ok("POST", f"{base}/items", {"name": "Ember Halberd"}, 201)
        self.assertEqual((first["id"], second["id"], first["iconSource"]), (0xBD, 0xBE, 20))
        self.assertNotEqual(first["key"], second["key"])
        self.assertEqual(self.ok("PUT", f"{base}/items/189", {"might": 20})["might"], 20)
        self.start()
        catalog = self.ok("GET", f"{base}/item-catalog")
        self.assertEqual((catalog["freeSlots"], catalog["nextId"]), (64, 0xBF))
        self.ok("DELETE", f"{base}/items/189")
        self.assertEqual(self.ok("GET", f"{base}/item-catalog")["nextId"], 0xBD)
        self.ok("DELETE", f"{base}/items/189", status=404)
        self.ok("PUT", f"{base}/items/250", {"might": 1}, 404)

    def test_vanilla_item_round_trip(self):
        records = rom_assets.catalog()["items"]
        for record in records:
            campaign.check_item(campaign.vanilla_item(record))  # every base item is editable

        self.ok("POST", "/api/projects", {"name": "S"}, 201)
        base = "/api/projects/s"
        items = {i["id"]: i for i in self.ok("GET", f"{base}/item-catalog")["items"]}
        for staff in (78, 79, 81, 82, 83, 85, 86):  # Mag/2 range staves
            self.assertEqual((items[staff]["minRange"], items[staff]["maxRange"]), (1, 0), staff)
        vulnerary = items[108]["description"].split("\n")
        self.assertEqual(len(vulnerary), 2, vulnerary)
        self.assertTrue(all(line.strip() for line in vulnerary), vulnerary)

        physic = self.ok("PUT", f"{base}/items/78", {"price": 500})
        self.assertEqual((physic["status"], physic["price"], physic["maxRange"]), ("edited", 500, 0))
        copy = self.ok("POST", f"{base}/items", {"template": 78}, 201)
        self.assertEqual((copy["minRange"], copy["maxRange"]), (1, 0))
        self.ok("PUT", f"{base}/items/78", {"minRange": 2}, 400)

    def test_map_validation(self):
        self.ok("POST", "/api/projects", {"name": "P"}, 201)
        good = {"width": 2, "height": 1, "legend": {".": 4}, "rows": [".."]}
        self.ok("PUT", "/api/projects/p/maps/m", good)
        for bad in ({"rows": ["."]}, {"rows": ["?."]}, {"legend": {".": 3}}, {"width": 65},
                    {"floors": [{"width": 1}]}):
            self.ok("PUT", "/api/projects/p/maps/m", {**good, **bad}, 400)
        self.ok("PUT", "/api/projects/p/units", {"units": []}, 400)
        self.assertEqual(self.ok("GET", "/api/projects/p/maps/m")["rows"], [".."])

    def test_tilesets(self):
        tilesets = self.ok("GET", "/api/tilesets")
        self.assertGreater(len(tilesets), 10)
        self.assertEqual(len(tilesets[0]["terrain"]), 1024)
        for tileset in tilesets:
            self.assert_png(f"/api/tilesets/{tileset['id']}.png", (512, 512))

    def test_terrains(self):
        self.ok("POST", "/api/projects", {"name": "S", "template": "starter"}, 201)
        base = "/api/projects/s"
        data = self.ok("GET", f"{base}/terrains")
        vanilla = data["vanilla"]
        self.assertEqual((len(vanilla), data["terrains"]), (65, {}))
        plains, forest, river = vanilla[1], vanilla[0x0C], vanilla[0x10]
        self.assertEqual((plains["def"], plains["avo"], plains["costs"]["foot"]), (0, 0, 1))
        self.assertEqual((forest["def"], forest["avo"], forest["costs"]["foot"],
                          forest["costs"]["flier"]), (1, 20, 2, 1))
        self.assertEqual((river["costs"]["cavalry"], river["costs"]["foot"], river["costs"]["water"]), (-1, -1, 2))
        self.assertEqual(forest["name"], "Forest")

        new = {"name": "Conveyor", "def": 2, "avo": 5, "res": 1, "costs": {"foot": 3, "cavalry": -1}}
        saved = self.ok("PUT", f"{base}/terrains", {"terrains": {
            "12": {"name": "Deep Wood", "def": 3, "avo": 20, "costs": {"foot": 2, "mage": 4}},
            "1": {"def": 0, "costs": {"foot": 1}},  # all vanilla: dropped
            "65": new}})["terrains"]
        self.assertEqual(saved, {"12": {"name": "Deep Wood", "def": 3, "costs": {"mage": 4}}, "65": new})
        names = self.ok("GET", f"{base}/terrain-names")
        self.assertEqual((names[12], names[65]), ("Deep Wood", "Conveyor"))
        for bad in ({"200": new}, {"65": {"def": 1}}, {"1": {"def": 999}}, {"1": {"costs": {"foot": 16}}},
                    {"1": {"costs": {"boat": 1}}}, {"1": {"base": 2}}):
            self.ok("PUT", f"{base}/terrains", {"terrains": bad}, 400)

        # Metatile assignments and custom brushes, on the starter map's tileset.
        game_map = self.ok("GET", f"{base}/maps/ch01")
        tileset = next(t for t in self.ok("GET", f"{base}/tilesets")
                       if all(t[k] == v for k, v in game_map["tileset"].items()))
        url = f"{base}/tileset-configs/{tileset['id']}"
        tile = game_map["legend"][game_map["rows"][0][0]]
        brush = {"id": "belt", "name": "Belt", "paints": [65], "joins": [65], "tiles": [tile] * 16}
        config = self.ok("PUT", url, {"terrain": {str(tile >> 2): 65}, "brushes": [brush]})
        self.assertEqual((config["terrain"], config["brushes"]), ({str(tile >> 2): 65}, [brush]))
        for other in config["shared"]:
            self.assertEqual(self.ok("GET", f"{base}/tileset-configs/{other}")["terrain"], config["terrain"])
        for bad in ({"terrain": {"0": 66}}, {"terrain": {"1024": 1}}, {"brushes": [{**brush, "tiles": [0]}]},
                    {"brushes": [brush, brush]}, {"brushes": [{**brush, "paints": []}]}):
            self.ok("PUT", url, bad, 400)
        self.assertIn("still used", self.ok("PUT", f"{base}/terrains", {"terrains": {}}, 400)["error"])

        # Every vanilla brush the editor lists can be customised: its five stored fields.
        stored = ("id", "name", "paints", "joins", "tiles")
        vanilla_brushes = [b for b in self.ok("GET", f"{base}/tilesets/{tileset['id']}/brushes")
                           if b["source"] == "base"]
        self.assertTrue(vanilla_brushes)
        custom = [{key: b[key] for key in stored} for b in vanilla_brushes]
        custom[0] = {**custom[0], "name": "Mine", "tiles": [tile] * 16}
        self.assertEqual(self.ok("PUT", url, {"brushes": [brush, *custom]})["brushes"], [brush, *custom])
        listed = self.ok("GET", f"{base}/tilesets/{tileset['id']}/brushes")
        self.assertEqual([(b["id"], b["source"]) for b in listed],
                         [(b["id"], "project") for b in [brush, *custom]])
        self.ok("PUT", url, {"brushes": [brush]})

        self.start()  # everything came from disk
        effective = next(t for t in self.ok("GET", f"{base}/tilesets") if t["id"] == tileset["id"])
        self.assertEqual(effective["terrain"][tile >> 2], 65)
        brushes = self.ok("GET", f"{base}/tilesets/{tileset['id']}/brushes")
        self.assertEqual((brushes[0]["id"], brushes[0]["source"]), ("belt", "project"))

        self.ok("POST", f"{base}/build", {})
        out = self.dir / "s" / "build"
        rom = (out / "MyHack.gba").read_bytes()
        hooks = json.loads((out / "hooks.json").read_text(encoding="utf-8"))
        self.assertEqual(hooks["terrains"]["count"], 66)

        def pointer(offset):
            return struct.unpack_from("<I", rom, offset)[0] - build_rom.GBA

        blob = build_rom.lz77_decompress(rom, pointer(build_rom.ASSET_TABLE + 4 * tileset["config"]))
        self.assertEqual(blob[0x2000 + (tile >> 2)], 65)
        # Class 1 (a foot lord): relocated movement and bonus tables.
        record = rom_assets.CLASS_TABLE
        move, avo, defense = (pointer(record + at) for at in (0x38, 0x44, 0x48))
        self.assertNotEqual(move, 0x80B808)
        self.assertEqual((rom[move + 65], rom[move + 12], rom[move + 1]), (3, 2, 1))
        self.assertEqual((rom[avo + 65], rom[defense + 65], rom[defense + 12]), (5, 2, 3))
        for offset, _ in build_rom.MOVE_LOOP_BOUNDS:
            self.assertEqual(rom[offset], 65)
        names_at = pointer(0x1A254)
        for terrain, expected in ((12, "Deep Wood"), (65, "Conveyor")):
            msg = struct.unpack_from("<H", rom, names_at + 2 * terrain)[0]
            self.assertEqual(rom_assets.message(rom_assets.Rom(rom), msg), expected)

        # Vanilla-only overrides are edited in place; Reset to Vanilla drops them.
        self.ok("PUT", url, {"terrain": {}, "brushes": []})
        self.assertEqual(self.ok("PUT", f"{base}/terrains", {"terrains": {
            "12": {"costs": {"knight": -1}}}})["terrains"], {"12": {"costs": {"knight": -1}}})
        self.ok("POST", f"{base}/build", {})
        rom = (out / "MyHack.gba").read_bytes()
        self.assertEqual(pointer(record + 0x38), 0x80B808)
        for table in build_rom.MOVE_GROUPS[1][2]:  # knight: normal, rain, snow
            self.assertEqual(rom[table + 12], 0xFF)
        self.assertEqual(rom[build_rom.MOVE_LOOP_BOUNDS[0][0]], 0x40)
        self.assertEqual(self.ok("PUT", f"{base}/terrains", {"terrains": {}})["terrains"], {})

    def test_scripts(self):
        self.ok("POST", "/api/projects", {"name": "s", "template": "starter"}, 201)
        base = "/api/projects/s/scripts"
        self.assertEqual(self.ok("GET", base)["scripts"], [])
        self.assertEqual(self.ok("GET", base)["chapters"], [{"id": "ch01", "script": "ch01", "title": "ch01"}])

        source = '#load@opening\n@this\n  Seth&smile: "Hello."\n  +loadUnits(ambush)\n'
        self.assertEqual(self.ok("PUT", f"{base}/ch01", {"source": source})["source"], source)
        self.assertEqual(self.ok("GET", f"{base}/ch01")["source"], source)
        self.assertEqual(self.ok("GET", base)["scripts"], [{"name": "ch01", "chapter": "ch01"}])
        self.ok("PUT", f"{base}/common", {"source": "@greet\n  +waitMs(10)\n"})

        result = self.ok("POST", f"{base}/lint", {"name": "ch01", "source": source + "  +:greet()\n"})
        self.assertEqual(result["diagnostics"], [])
        self.assertEqual(result["stage"][0]["portrait"], 4)
        self.assertIn("LOAD1 ambush", [c["text"] for c in result["scripts"][0]["code"]])

        bad = '#load@opening\n  +loadUnits(ghosts)\n  Nobody: "Hi"\n  +setFlag(new_one)\n  +oops(\n'
        found = self.ok("POST", f"{base}/lint", {"name": "ch01", "source": bad})["diagnostics"]
        self.assertEqual([(d["line"], d["col"], d["severity"]) for d in found],
                         [(2, 3, "error"), (3, 3, "error"), (4, 3, "warning"), (5, 3, "error")])

        catalog = self.ok("GET", f"{base}/catalog?name=ch01")
        self.assertIn("showChoice", [c["name"] for c in catalog["commands"]])
        self.assertEqual((catalog["waves"], catalog["flags"]), (["ambush", "player"], ["ambush"]))
        self.assertIn({"name": "seth", "portrait": 4, "project": True}, catalog["units"])
        self.assertEqual(catalog["helpers"], ["greet"])
        self.assertIn(2, catalog["portraits"])

        self.ok("POST", "/api/projects/s/build", {})
        self.ok("PUT", f"{base}/ch01", {"source": bad})
        self.assertIn("ch01.rpgscript", self.ok("POST", "/api/projects/s/build", {}, 400)["error"])

        self.ok("PUT", f"{base}/lint", {"source": ""}, 400)
        self.ok("PUT", f"{base}/CON", {"source": ""}, 400)
        self.ok("PUT", f"{base}/x", {"source": 3}, 400)
        self.ok("POST", f"{base}/lint", {"name": "../x", "source": ""}, 400)
        self.ok("DELETE", f"{base}/common")
        self.ok("GET", f"{base}/common", status=404)
        self.ok("DELETE", f"{base}/common", status=404)

    def test_rom_features(self):
        self.ok("POST", "/api/projects", {"name": "s", "template": "starter"}, 201)
        base = "/api/projects/s"
        campaign = self.ok("GET", f"{base}/campaign")
        self.assertEqual(campaign["features"], dict.fromkeys(campaign_module.ROM_FEATURES, False))
        self.assertEqual(set(campaign_module.ROM_FEATURES), set(build_rom.FEATURE_PATCHES))
        vanilla = Path(rom_assets.base_rom_path()).read_bytes()

        def build(features):
            self.ok("PUT", f"{base}/campaign", {"chapters": campaign["chapters"], "features": features})
            self.ok("POST", f"{base}/build", {})
            out = self.dir / "s" / "build"
            return (out / "MyHack.gba").read_bytes(), (out / "MyHack.bps").read_bytes()

        # The checked-in machine code must be regenerated when its source changes.
        source = SERVER.parent / "tools" / "fe8_features_src" / "features.c"
        self.assertEqual(hashlib.sha1(source.read_bytes().replace(b"\r", b"")).hexdigest(),
                         build_rom.fe8_features.blob.SOURCE_SHA1, "run tools/gen_fe8_features.py")

        plain = build({})[0]
        tier2 = ("dangerZone", "supportHearts", "enemyPhaseSkip", "mapHpBars", "growthDisplay", "mapBattleStats")
        hooks = (0x152F4, 0x28290, 0x59AB54, 0x59D934, 0x205B24, 0xA00A54, 0x9A36A4)
        for offset in hooks:
            self.assertEqual(plain[offset:offset + 4], vanilla[offset:offset + 4], hex(offset))
        rom, patch = build(dict.fromkeys(campaign_module.ROM_FEATURES, True))
        for offset in hooks:
            self.assertNotEqual(rom[offset:offset + 8], vanilla[offset:offset + 8], hex(offset))
        self.assertEqual(test_rom.apply_bps(vanilla, patch), rom)
        for key in tier2:
            single = build({key: True})[0]
            self.assertNotEqual(single, plain, key)
        # The stats HUD also works beside the stationary banner alone; off leaves no trace.
        both, patch = build({"mapBattleStats": True, "stationaryMapBattleBanner": True})
        self.assertEqual(test_rom.apply_bps(vanilla, patch), both)
        self.assertNotEqual(both[0x9A36A4:0x9A36A8], vanilla[0x9A36A4:0x9A36A8])
        self.assertEqual(build({"mapBattleStats": False})[0], plain)
        self.assertEqual(build({})[0], plain)

    def test_build_endpoint_and_rom(self):
        self.ok("POST", "/api/projects", {"name": "s", "template": "starter"}, 201)
        base = "/api/projects/s"
        self.ok("GET", f"{base}/rom/MyHack.gba", status=404)
        started = time.monotonic()
        result = self.ok("POST", f"{base}/build?chapter=ch01", {})
        self.assertLess(time.monotonic() - started, 5)
        self.assertEqual((result["status"], result["errors"], result["romUrl"]),
                         ("ok", [], f"{base}/rom/MyHack.gba"))
        self.assertEqual(result["quickBoot"], {"chapter": "ch01", "rom_chapter": 0})
        self.assertIsInstance(result["elapsedMs"], int)
        rom = self.ok("GET", result["romUrl"])
        self.assertEqual(len(rom), 0x1000000)
        self.assertEqual(hashlib.sha1(rom).hexdigest(), result["romSha1"])

        self.assertIn("unknown chapter", self.ok("POST", f"{base}/build?chapter=ch09", {}, 400)["error"])
        self.ok("POST", f"{base}/build?chapter=..", {}, 400)
        self.ok("POST", f"{base}/build", {"chapter": 3}, 400)
        self.ok("PUT", f"{base}/scripts/ch01", {"source": "#load@opening\n  +oops(\n"})
        failed = self.ok("POST", f"{base}/build", {}, 400)
        self.assertEqual(failed["status"], "error")
        self.assertIn("ch01.rpgscript", failed["errors"][0])

    def test_quick_boot_patch(self):
        """A later slot is copied over slot 1, and only MyHack.gba carries the patch."""
        base_rom = rom_assets.base_rom_path()
        original = Path(base_rom).read_bytes()
        rom = build_rom.Rom(original)
        build_rom.quick_boot(rom, 4)

        def record(data, slot):
            start = build_rom.CHAPTER_TABLE + slot * build_rom.CHAPTER_SIZE
            return data[start:start + build_rom.CHAPTER_SIZE]

        def opening(slot):
            events = record(rom.data, slot)[0x74]
            group = rom.u32(build_rom.ASSET_TABLE + 4 * events) - build_rom.GBA
            at = rom.u32(group + 4 * 18) - build_rom.GBA
            return [rom.u32(at + 4 * i) for i in range(3)]

        self.assertEqual(record(rom.data, 1), record(original, 4))
        self.assertEqual(opening(0)[:2], build_rom.command(build_rom.EV_CHANGECHAPTER, 3, 1)
                         + build_rom.command(build_rom.EV_END))
        self.assertEqual(opening(1)[0], build_rom.command(build_rom.EV_FADE, 0, 16)[0])

        self.ok("POST", "/api/projects", {"name": "s", "template": "starter"}, 201)
        out = self.dir / "s" / "build"
        self.ok("POST", "/api/projects/s/build", {})
        clean = (out / "MyHack.bps").read_bytes()
        chapter = self.ok("GET", "/api/projects/s/chapters/ch01")
        self.assertEqual(chapter["rom_chapter"], 0)  # slot 0 needs no patch
        self.ok("POST", "/api/projects/s/build?chapter=ch01", {})
        self.assertEqual((out / "MyHack.bps").read_bytes(), clean)

    def test_launch_native(self):
        self.ok("POST", "/api/projects", {"name": "s", "template": "starter"}, 201)
        url = "/api/projects/s/launch-native"
        exe = self.dir / "fe8.exe"
        with mock.patch.dict(os.environ, {"FE8_NATIVE_EXE": str(exe)}), \
                mock.patch.object(projects, "subprocess") as launcher:
            popen = launcher.Popen  # only the launcher's: the build runs the ARM compiler
            popen.return_value.pid = 1234
            self.assertIn("not found", self.ok("POST", url, {}, 503)["error"])
            dry = self.ok("POST", url, {"chapter": "ch01", "dryRun": True})
            self.assertFalse(dry["launched"])
            popen.assert_not_called()

            exe.write_bytes(b"")
            cache = self.dir / "CMakeCache.txt"
            cache.write_text("FE8_REGION:STRING=eu\n", encoding="utf-8")
            self.assertIn("EU ROM", self.ok("POST", url, {}, 503)["error"])
            popen.assert_not_called()
            cache.write_text("FE8_REGION:STRING=us\n", encoding="utf-8")
            result = self.ok("POST", url, {"chapter": "ch01"})
            self.assertEqual((result["launched"], result["pid"]), (True, 1234))
            output = (self.dir / "s" / "build").resolve()
            command = [str(exe), "--skip-intro", "--rom", str(output / "MyHack.gba"),
                       "--save", str(output / "native-test.sav")]
            self.assertEqual(result["command"], command)
            self.assertEqual(dry["command"], command)
            self.assertTrue((output / "MyHack.gba").is_file())
            (args, kwargs), = popen.call_args_list
            self.assertEqual(args[0], command)
            self.assertEqual(kwargs["env"]["FE8_DEV_SKIP_ROM_CHECK"], "1")
            self.assertEqual(kwargs["cwd"], exe.parent)

    def test_map_sprites(self):
        images = {faction: self.assert_png(f"/api/sprites/map/1.png?faction={faction}", (16, 16))
                  for faction in ("player", "enemy", "npc")}
        self.assertEqual(len(set(images.values())), 3, "factions must use different palettes")
        sizes = {(16, 16), (16, 32), (32, 32)}
        for sprite in rom_assets.sprite_ids():
            data = rom_assets.map_sprite_png(sprite)
            self.assertIn(struct.unpack(">II", data[16:24]), sizes)
        self.ok("GET", "/api/sprites/map/999.png", status=404)
        self.ok("GET", "/api/sprites/map/1.png?faction=x", status=404)

    def test_portraits_and_icons(self):
        eirika = self.assert_png("/api/portraits/2.png", (80, 72))
        self.assertNotEqual(eirika, self.assert_png("/api/portraits/4.png", (80, 72)))
        self.assert_png("/api/portraits/2.png?mini=1", (32, 32))
        for portrait in rom_assets.portrait_ids():
            rom_assets.portrait_png(portrait)
        self.assert_png("/api/portraits/114.png", (80, 72))  # class card
        self.assert_png("/api/icons/item/9.png", (16, 16))
        for affinity in range(1, 8):
            self.assert_png(f"/api/icons/affinity/{affinity}.png", (16, 16))
        self.ok("GET", "/api/portraits/0.png", status=404)
        self.ok("GET", "/api/icons/item/0.png", status=404)
        self.ok("GET", "/api/icons/affinity/8.png", status=404)

    def test_custom_portrait_and_sprite_import_and_build(self):
        import base64
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
        import fe8_gfx

        self.ok("POST", "/api/projects", {"name": "Art Test", "template": "starter"}, status=201)
        assets = self.ok("GET", "/api/projects/art-test/assets")
        self.assertTrue(len(assets["portraits"]) >= 100)
        self.assertTrue(len(assets["sprites"]) >= 100)
        next_pid = assets["nextPortraitId"]
        next_sid = assets["nextSpriteId"]

        # Create a 24-color synthetic PNG portrait to verify 16-color GBA quantization.
        rgba = bytearray(80 * 72 * 4)
        for y in range(72):
            for x in range(80):
                i = (y * 80 + x) * 4
                if x < 10 or x >= 70 or y < 8:
                    rgba[i:i + 4] = b"\x00\x00\x00\x00"
                else:
                    rgba[i:i + 4] = bytes(((x * 3) & 0xFF, (y * 3) & 0xFF, ((x + y) * 2) & 0xFF, 255))
        sample_b64 = base64.b64encode(fe8_gfx.encode_png(80, 72, rgba)).decode("ascii")

        created_p = self.ok("POST", "/api/projects/art-test/portraits", {
            "name": "Aeloria", "pngBase64": sample_b64, "registerSpeaker": True,
        }, status=201)
        self.assertEqual(created_p["id"], next_pid)
        self.assertEqual(created_p["status"], "new")
        self.assertEqual(created_p["speaker"], "aeloria")
        self.assert_png(f"/api/projects/art-test/portraits/{next_pid}.png", (80, 72))
        self.assert_png(f"/api/projects/art-test/portraits/{next_pid}.png?mini=1", (32, 32))

        # Verify RPGScript lints cleanly with the new custom portrait speaker.
        linted = self.ok("POST", "/api/projects/art-test/scripts/lint", {
            "name": "intro", "source": '@intro\n  +showPortrait(Aeloria, farLeft)\n  Aeloria: "Hi!"\n',
        })
        self.assertEqual(linted["diagnostics"], [])
        self.assertEqual(linted["stage"][0]["cast"][0]["portrait"], next_pid)

        # Import a 16x16 custom map sprite and verify 3-faction recoloring.
        s_rgba = bytearray(16 * 16 * 4)
        for y in range(2, 14):
            for x in range(3, 13):
                i = (y * 16 + x) * 4
                if y == 2 or y == 13 or x == 3 or x == 12:
                    s_rgba[i:i + 4] = bytes((24, 24, 32, 255))
                elif y < 6:
                    s_rgba[i:i + 4] = bytes((240, 210, 170, 255))
                elif y < 10:
                    s_rgba[i:i + 4] = bytes((40, 120, 230, 255))
                else:
                    s_rgba[i:i + 4] = bytes((180, 210, 250, 255))
        sprite_b64 = base64.b64encode(fe8_gfx.encode_png(16, 16, s_rgba)).decode("ascii")
        created_s = self.ok("POST", "/api/projects/art-test/sprites", {
            "name": "Spellblade", "size": 0, "pngBase64": sprite_b64,
        }, status=201)
        self.assertEqual(created_s["id"], next_sid)
        p_img = self.assert_png(f"/api/projects/art-test/sprites/map/{next_sid}.png?faction=player", (16, 16))
        e_img = self.assert_png(f"/api/projects/art-test/sprites/map/{next_sid}.png?faction=enemy", (16, 16))
        self.assertNotEqual(p_img, e_img)

        # Build the ROM and verify custom portrait & sprite are packed into MyHack.gba.
        built = self.ok("POST", "/api/projects/art-test/build", {})
        self.assertTrue(built["romSha1"])
        hooks = json.loads((self.dir / "art-test" / "build" / "hooks.json").read_text(encoding="utf-8"))
        self.assertEqual([p["id"] for p in hooks["custom_portraits"]], [next_pid])
        self.assertEqual([s["id"] for s in hooks["custom_sprites"]], [next_sid])

        # Clean up custom assets via DELETE.
        self.ok("DELETE", f"/api/projects/art-test/portraits/{next_pid}")
        self.ok("DELETE", f"/api/projects/art-test/sprites/{next_sid}")

    def assert_indexed(self, path, size):
        """An on-disk export: 8-bit indexed, 16-color PLTE, index 0 transparent."""
        data = path.read_bytes()
        self.assertEqual(struct.unpack(">IIBB", data[16:26]), (*size, 8, 3), path)
        self.assertEqual(data[33:41], struct.pack(">I", 48) + b"PLTE", path)
        self.assertIn(struct.pack(">I", 1) + b"tRNS\0", data, path)
        return fe8_gfx.read_gba_indices(data)

    def test_portrait_clone_and_mini_edit(self):
        api = "/api/projects/clone-p"
        self.ok("POST", "/api/projects", {"name": "Clone P", "template": "starter"}, status=201)
        folder = self.dir / "clone-p"
        exported = self.ok("POST", f"{api}/portraits/2/export", {})
        mug = self.assert_indexed(folder / exported["file"], (80, 72))
        mini = self.assert_indexed(folder / exported["mini"], (32, 32))
        self.assertEqual(mug[3], mini[3])

        clone = self.ok("POST", f"{api}/portraits/2/clone", {}, status=201)
        self.assertEqual(clone["status"], "new")
        self.assertGreater(clone["id"], 256)
        self.assertEqual(self.assert_indexed(folder / clone["file"], (80, 72))[2], mug[2])
        self.assert_indexed(folder / clone["mini"], (32, 32))

        def built_mini():
            self.ok("POST", f"{api}/build", {})
            hooks = json.loads((folder / "build" / "hooks.json").read_text(encoding="utf-8"))
            entry = next(p for p in hooks["custom_portraits"] if p["id"] == clone["id"])
            rom = (folder / "build" / "MyHack.gba").read_bytes()
            return build_rom.lz77_decompress(rom, entry["mini"] - build_rom.GBA)

        before = built_mini()
        # Paint one row of the mini as Aseprite would: same palette, new indices.
        _, _, indices, palette, _ = fe8_gfx.read_gba_indices((folder / clone["mini"]).read_bytes())
        indices[:32] = bytes([5]) * 32
        (folder / clone["mini"]).write_bytes(fe8_gfx.encode_indexed_png(32, 32, indices, palette))
        after = built_mini()
        self.assertNotEqual(before, after)
        self.assertEqual(bytes(after[:4]), b"\x55" * 4)  # palette order survives the build

        # Standalone mini import keeps the large portrait untouched.
        large = (folder / clone["file"]).read_bytes()
        flat = fe8_gfx.encode_png(32, 32, bytearray(b"\0\0\0\0" * 32 + b"\xff\xff\xff\xff" * 992))
        self.ok("POST", f"{api}/portraits/{clone['id']}/mini",
                {"pngBase64": base64.b64encode(flat).decode("ascii")})
        self.assertEqual((folder / clone["file"]).read_bytes(), large)
        self.assertNotEqual(built_mini(), after)

    def test_item_icon_pipeline(self):
        api = "/api/projects/icons-p"
        self.ok("POST", "/api/projects", {"name": "Icons P", "template": "starter"}, status=201)
        folder = self.dir / "icons-p"
        base = rom_assets.load().data
        start, size = fe8_gfx.ITEM_ICON_TILES, fe8_gfx.ITEM_ICON_SIZE
        palette = [base[fe8_gfx.ITEM_ICON_PALETTE + 2 * i] | base[fe8_gfx.ITEM_ICON_PALETTE + 2 * i + 1] << 8
                   for i in range(16)]

        listed = self.ok("GET", f"{api}/icons")
        self.assertEqual((len(listed["icons"]), listed["nextIconId"]), (224, 224))
        self.assertEqual({i["status"] for i in listed["icons"]}, {"vanilla"})

        # The live preview and the export of a vanilla icon keep the ROM's indices.
        def tiles_of(png):
            return fe8_gfx.pack_item_icon(png, palette)["tiles_4bpp"]

        vanilla = bytes(base[start + size:start + 2 * size])
        self.assertEqual(tiles_of(self.ok("GET", f"{api}/icons/1.png")), vanilla)
        exported = self.ok("POST", f"{api}/icons/1/export", {})
        self.assertEqual(exported["file"], "assets/icons/i_1.png")
        png = self.assert_indexed(folder / exported["file"], (16, 16))
        self.assertEqual(tiles_of((folder / exported["file"]).read_bytes()), vanilla)

        # An edit saved by Aseprite survives a second export.
        indices = bytearray(png[2])
        indices[:16] = bytes([5]) * 16
        edited = fe8_gfx.encode_indexed_png(16, 16, indices, palette)
        (folder / exported["file"]).write_bytes(edited)
        self.ok("POST", f"{api}/icons/1/export", {})
        self.assertEqual((folder / exported["file"]).read_bytes(), edited)

        def build():
            self.ok("POST", f"{api}/build", {})
            out = folder / "build"
            rom = (out / "MyHack.gba").read_bytes()
            self.assertEqual(test_rom.apply_bps(bytes(base), (out / "MyHack.bps").read_bytes()), rom)
            return rom, json.loads((out / "hooks.json").read_text(encoding="utf-8"))

        def u32(rom, at):
            return int.from_bytes(rom[at:at + 4], "little")

        # Vanilla ids only: the sheet is patched where it is and no code changes.
        rom, hooks = build()
        self.assertEqual(rom[start + size:start + 2 * size], tiles_of(edited))
        self.assertEqual(rom[start:start + size], bytes(base[start:start + size]))
        for offset in (0x36B4, 0x3788):
            self.assertEqual(u32(rom, offset), build_rom.GBA + start)
        for offset, before, _ in build_rom.ICON_TABLE_STRIDE:
            self.assertEqual(rom[offset:offset + 2], before.to_bytes(2, "little"))

        # Clone and import make new ids, which move the sheet to free space.
        clone = self.ok("POST", f"{api}/icons/1/clone", {}, status=201)
        self.assertEqual((clone["id"], clone["status"]), (224, "new"))
        self.assertEqual((folder / clone["file"]).read_bytes(), edited)
        red = fe8_gfx.encode_png(32, 32, bytearray(b"\0\0\0\0" * 32 + b"\xff\0\0\xff" * 992))
        encoded = base64.b64encode(red).decode("ascii")
        imported = self.ok("POST", f"{api}/icons", {"pngBase64": encoded, "name": "Ruby"}, status=201)
        self.assertEqual((imported["id"], imported["name"]), (225, "Ruby"))
        self.assert_indexed(folder / imported["file"], (16, 16))
        listed = self.ok("GET", f"{api}/icons")
        self.assertEqual([i["status"] for i in listed["icons"] if i["id"] in (1, 224, 225)],
                         ["edited", "new", "new"])

        rom, hooks = build()
        entries = {e["id"]: e["address"] - build_rom.GBA for e in hooks["custom_icons"]}
        sheet = entries[224] - 224 * size
        self.assertGreaterEqual(sheet, build_rom.FREE_START)
        for offset in (0x36B4, 0x3788):
            self.assertEqual(u32(rom, offset), build_rom.GBA + sheet)
        for offset, _, after in build_rom.ICON_TABLE_STRIDE:
            self.assertEqual(rom[offset:offset + 2], after.to_bytes(2, "little"))
        for icon_id, path in ((1, exported["file"]), (224, clone["file"]), (225, imported["file"])):
            self.assertEqual(rom[entries[icon_id]:entries[icon_id] + size],
                             tiles_of((folder / path).read_bytes()), icon_id)
        # Untouched icons are copied, including the one the rankless mechanic draws.
        for icon_id in (0, build_rom.RANKLESS_ICON):
            self.assertEqual(rom[sheet + icon_id * size:sheet + (icon_id + 1) * size],
                             rom[start + icon_id * size:start + (icon_id + 1) * size])

        # Reset and delete.
        for icon_id in (1, 224, 225):
            self.ok("DELETE", f"{api}/icons/{icon_id}")
            self.assertFalse((folder / f"assets/icons/i_{icon_id}.png").exists())
        self.assertEqual(tiles_of(self.ok("GET", f"{api}/icons/1.png")), vanilla)
        self.ok("DELETE", f"{api}/icons/1", status=404)
        self.ok("GET", f"{api}/icons/224.png", status=404)
        self.ok("POST", f"{api}/icons/224/export", {}, status=404)
        self.ok("POST", f"{api}/icons", {"pngBase64": encoded, "id": 256}, status=400)
        self.ok("POST", f"{api}/icons", {"pngBase64": "bm90IGEgcG5n"}, status=400)
        rom, hooks = build()
        self.assertEqual(hooks["custom_icons"], [])
        self.assertEqual(u32(rom, 0x36B4), build_rom.GBA + start)

        # 254 is the last usable id: the game stores iconId+1 in a byte, 0 meaning free.
        self.ok("POST", f"{api}/icons", {"pngBase64": encoded, "id": 255}, status=400)
        for icon_id in range(224, 255):
            self.assertEqual(self.ok("POST", f"{api}/icons", {"pngBase64": encoded}, status=201)["id"], icon_id)
        self.assertIsNone(self.ok("GET", f"{api}/icons")["nextIconId"])
        self.ok("POST", f"{api}/icons", {"pngBase64": encoded}, status=400)
        self.ok("POST", f"{api}/icons/1/clone", {}, status=400)

    def test_giant_map_sprites(self):
        api = "/api/projects/giant-test"
        self.ok("POST", "/api/projects", {"name": "Giant Test", "slug": "giant-test"}, status=201)
        folder = self.dir / "giant-test"
        player = rom_assets.map_sprite_palette_bgr555("player")
        created = {}
        for size, width in ((3, 48), (4, 64)):
            # "New Giant Sprite": no PNG, a placeholder sheet to edit.
            new = self.ok("POST", f"{api}/sprites", {"name": f"Giant {width}", "size": size}, status=201)
            self.assertEqual((new["size"], new["status"]), (size, "new"))
            exported = self.ok("POST", f"{api}/sprites/{new['id']}/export", {})
            self.assert_indexed(folder / exported["file"], (width, width * 3))
            # Import an edited indexed sheet drawn in another faction's palette.
            indices = bytes((x + y // width) % 16 for y in range(width * 3) for x in range(width))
            sheet = fe8_gfx.encode_indexed_png(
                width, width * 3, indices, rom_assets.map_sprite_palette_bgr555("enemy"))
            self.ok("POST", f"{api}/sprites", {"id": new["id"], "name": new["name"],
                    "pngBase64": base64.b64encode(sheet).decode("ascii")}, status=201)
            self.assertEqual((folder / exported["file"]).read_bytes(),
                             fe8_gfx.encode_indexed_png(width, width * 3, indices, player))
            for faction in ("player", "enemy", "npc"):
                url = f"{api}/sprites/map/{new['id']}.png?faction={faction}"
                self.assert_png(url, (width, width))
                self.assert_png(f"{url}&strip=1", (width, width * 3))
            created[new["id"]] = size
        self.ok("POST", f"{api}/sprites", {"name": "no png", "size": 2}, status=400)
        self.ok("POST", f"{api}/sprites", {"name": "too big", "size": 5}, status=400)
        listed = {s["id"]: s["size"] for s in self.ok("GET", f"{api}/assets")["sprites"] if s["id"] in created}
        self.assertEqual(listed, created)

        # The ROM keeps a 32x32 stand-in in FE8's table and the giant frames beside it.
        self.assertTrue(self.ok("POST", f"{api}/build", {})["romSha1"])
        hooks = json.loads((folder / "build" / "hooks.json").read_text(encoding="utf-8"))
        self.assertEqual({g["sprite"]: g["size"] for g in hooks["mechanics"]["giants"]}, created)
        self.assertEqual({s["id"]: s["size"] for s in hooks["custom_sprites"]}, created)
        self.assertEqual([h["name"] for h in hooks["custom_hooks"] if h["kind"] == "giant"],
                         ["Hook_PutUnitSpritesOam"])

    def test_sprite_clone_and_moving(self):
        api = "/api/projects/clone-s"
        self.ok("POST", "/api/projects", {"name": "Clone S", "template": "starter"}, status=201)
        folder = self.dir / "clone-s"
        merc = next(c for c in self.ok("GET", f"{api}/class-catalog")["classes"] if c["id"] == 15)
        source = merc["spriteId"]
        listed = next(s for s in self.ok("GET", f"{api}/assets")["sprites"] if s["id"] == source)
        self.assertIn(15, listed["classIds"])

        clone = self.ok("POST", f"{api}/sprites/{source}/clone", {"classId": 15, "name": "Copy"}, status=201)
        sid = clone["id"]
        self.assert_indexed(folder / clone["file"], (16, 48))
        moving = self.assert_indexed(folder / clone["moving"], (480, 32))
        self.assert_png(f"{api}/sprites/map/{sid}.png?faction=enemy&strip=1", (16, 48))
        self.assert_png(f"{api}/sprites/{sid}/moving.png?faction=npc", (480, 32))

        # A sheet saved with the enemy palette keeps its indices.
        enemy = rom_assets.map_sprite_palette_bgr555("enemy")
        (folder / clone["moving"]).write_bytes(fe8_gfx.encode_indexed_png(480, 32, moving[2], enemy))
        self.assertEqual(fe8_gfx.pack_moving_map_sprite(
            (folder / clone["moving"]).read_bytes(), rom_assets.map_sprite_palette_bgr555("player"),
            alt_palettes=[enemy])["strip_indices"], bytes(moving[2]))

        # A class switched to the clone builds with the clone's moving sheet.
        self.ok("PUT", f"{api}/classes/15", {"spriteId": sid})
        self.ok("POST", f"{api}/build", {})
        hooks = json.loads((folder / "build" / "hooks.json").read_text(encoding="utf-8"))
        self.assertIn(sid, [s["id"] for s in hooks["custom_sprites"]])
        built = next(m for m in hooks["custom_moving_sprites"] if m.get("spriteId") == sid)
        self.assertEqual(built["classIds"], [15])
        exported = self.ok("POST", f"{api}/moving-sprites/15/export", {})
        self.assertEqual(exported["file"], clone["moving"])

        # Export + reset of a vanilla sprite's moving sheet.
        self.ok("DELETE", f"{api}/classes/15")
        edit = self.ok("POST", f"{api}/sprites/{source}/moving/export", {"classId": 15})
        self.assert_indexed(folder / edit["file"], (480, 32))
        self.ok("DELETE", f"{api}/sprites/{source}")
        self.assertFalse((folder / edit["file"]).exists())
        self.ok("DELETE", f"{api}/sprites/{sid}")
        self.assertFalse((folder / clone["moving"]).exists())

    def test_install_aseprite_palettes(self):
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / "palettes"
            with mock.patch.dict(os.environ, {"ASEPRITE_PALETTES_DIR": str(target)}):
                result = self.ok("POST", "/api/settings/install-aseprite-palettes", {})
            self.assertEqual(result["path"], str(target))
            self.assertEqual(sorted(p.name for p in target.iterdir()),
                             sorted(f"fe8-unit-{n}.gpl" for n in ("player", "enemy", "npc", "link", "grey")))
            lines = (target / "fe8-unit-player.gpl").read_text().splitlines()
            self.assertEqual(lines[0], "GIMP Palette")
            self.assertEqual(len(lines), 4 + 16)

    def test_install_paintdotnet_palettes(self):
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / "Palettes"
            with mock.patch.dict(os.environ, {"PAINTDOTNET_PALETTES_DIR": str(target)}):
                result = self.ok("POST", "/api/settings/install-paintdotnet-palettes", {})
            self.assertEqual(result["path"], str(target))
            self.assertEqual(sorted(p.name for p in target.iterdir()),
                             sorted(f"fe8-unit-{n}.txt" for n in ("player", "enemy", "npc", "link", "grey")))
            lines = (target / "fe8-unit-player.txt").read_text().splitlines()
            self.assertEqual(lines[0], "; paint.net Palette File")
            colors = [line for line in lines if not line.startswith(";")]
            self.assertEqual(len(colors), 16)
            for hex_color in colors:
                self.assertRegex(hex_color, r"^FF[0-9A-F]{6}$")

    def test_custom_tileset_palette_and_build(self):
        self.ok("POST", "/api/projects", {"name": "Pal Test", "template": "starter"}, status=201)
        pal = self.ok("GET", "/api/projects/pal-test/tileset-palettes/1")
        self.assertEqual(len(pal["colors"]), 160)
        self.assertFalse(pal["edited"])
        before = self.assert_png("/api/projects/pal-test/tilesets/1.png", (512, 512))

        # Recolor swatches to a warm sunset palette (multiple distinct colors) and save.
        ramp = ["#402010", "#904020", "#c86030", "#e0a050"]
        tinted = [ramp[i % len(ramp)] if i % 16 else c for i, c in enumerate(pal["colors"])]
        updated = self.ok("PUT", "/api/projects/pal-test/tileset-palettes/1", {"colors": tinted})
        self.assertTrue(updated["edited"])
        after = self.assert_png("/api/projects/pal-test/tilesets/1.png", (512, 512))
        self.assertNotEqual(before, after)

        # Build the ROM and verify gChapterDataAssetTable repointed the palette asset.
        self.ok("POST", "/api/projects/pal-test/build", {})
        hooks = json.loads((self.dir / "pal-test" / "build" / "hooks.json").read_text(encoding="utf-8"))
        self.assertIn(pal["paletteAsset"], hooks["tileset_palettes"])

        # Reset back to vanilla.
        reset = self.ok("PUT", "/api/projects/pal-test/tileset-palettes/1", {"colors": None})
        self.assertFalse(reset["edited"])
        self.assertEqual(self.assert_png("/api/projects/pal-test/tilesets/1.png", (512, 512)), before)

    def test_character_editor_and_item_uses(self):
        self.ok("POST", "/api/projects", {"name": "Bob Test", "template": "starter"}, status=201)
        cat = self.ok("GET", "/api/projects/bob-test/character-catalog")
        self.assertEqual(len(cat["characters"]), 255)
        self.assertEqual(cat["nextId"], 47)

        # Create Bob: Sword-wielding Mercenary (class 15, C Sword = 71).
        bob = self.ok("POST", "/api/projects/bob-test/characters", {
            "name": "Bob",
            "description": "A stout mercenary.",
            "defaultClass": 15,
            "portraitId": 2,
            "weaponRanks": [71, 0, 0, 0, 0, 0, 0, 0],
        }, status=201)
        self.assertEqual(bob["id"], 47)
        self.assertEqual(bob["status"], "new")
        self.assertEqual(bob["name"], "Bob")

        # Update Bob's base HP and verify catalog overlay reflects Bob.
        updated = self.ok("PUT", "/api/projects/bob-test/characters/47", {"baseStats": {"hp": 3}})
        self.assertEqual(updated["baseStats"]["hp"], 3)
        proj_cat = self.ok("GET", "/api/projects/bob-test/catalog")
        self.assertEqual(next(c for c in proj_cat["characters"] if c["id"] == 47)["name"], "Bob")

        # Give Bob Iron Blade (id 5) + Vulnerary (id 108) with 2 of 3 uses, place on ch01, and build.
        items_doc = self.ok("GET", "/api/projects/bob-test/items")
        items_doc["items"]["iron_blade"] = {"id": 5}
        self.ok("PUT", "/api/projects/bob-test/items", items_doc)
        units_doc = self.ok("GET", "/api/projects/bob-test/units")
        units_doc["units"]["bob"] = {
            "character": 47, "class": 15, "level": 1, "portrait": 2,
            "items": ["iron_blade", "vulnerary"], "itemUses": {"1": 2},
        }
        self.ok("PUT", "/api/projects/bob-test/units", units_doc)
        ch01 = self.ok("GET", "/api/projects/bob-test/chapters/ch01")
        ch01["units"]["player"].append({"unit": "bob", "x": 3, "y": 8})
        self.ok("PUT", "/api/projects/bob-test/chapters/ch01", ch01)

        self.ok("POST", "/api/projects/bob-test/build", {})
        hooks = json.loads((self.dir / "bob-test" / "build" / "hooks.json").read_text(encoding="utf-8"))
        self.assertIn(47, hooks["custom_characters"])
        rom_bytes = (self.dir / "bob-test" / "build" / "MyHack.gba").read_bytes()
        rec = build_rom.CHARACTER_TABLE + (47 - 1) * build_rom.CHARACTER_SIZE
        self.assertEqual(rom_bytes[rec + 0x05], 15)  # Mercenary
        self.assertEqual(rom_bytes[rec + 0x14], 71)  # C Sword
        self.assertEqual(struct.unpack_from("<b", rom_bytes, rec + 0x0C)[0], 3)  # base HP

        # Delete / reset Bob back to vanilla.
        restored = self.ok("DELETE", "/api/projects/bob-test/characters/47")
        self.assertEqual(restored["status"], "vanilla")

    def test_class_editor_and_battle_sprites(self):
        self.ok("POST", "/api/projects", {"name": "Class Test", "template": "starter"}, status=201)
        cat = self.ok("GET", "/api/projects/class-test/class-catalog")
        self.assertEqual(len(cat["classes"]), 127)
        merc = next(c for c in cat["classes"] if c["id"] == 15)
        self.assertEqual(merc["name"], "Mercenary")
        self.assertTrue(len(merc["battleAnims"]) >= 1)

        # Verify real battle animation PNG + frames (regular & crit) + moving sprite strip.
        anim_id = merc["battleAnims"][0]["animId"]
        p_png = self.assert_png(f"/api/sprites/battle/{anim_id}.png?faction=player&mode=8", (128, 96))
        e_png = self.assert_png(f"/api/sprites/battle/{anim_id}.png?faction=enemy&mode=8", (128, 96))
        self.assertNotEqual(p_png, e_png)
        self.assert_png(f"/api/sprites/map/{merc['spriteId']}.png?faction=player&frame=1", (16, 16))
        self.assert_png("/api/sprites/moving/15.png?faction=player", (480, 32))
        atk_frames = self.ok("GET", f"/api/sprites/battle/{anim_id}/frames?faction=player&mode=0")
        crit_frames = self.ok("GET", f"/api/sprites/battle/{anim_id}/frames?faction=player&mode=2")
        self.assertGreater(len(atk_frames["frames"]), 10)
        self.assertGreater(len(crit_frames["frames"]), len(atk_frames["frames"]))
        self.assertIsInstance(atk_frames["hitFrame"], int)
        self.assertIsInstance(crit_frames["hitFrame"], int)

        # Edit Mercenary stats/name and verify ROM compilation patches CLASS_TABLE.
        updated = self.ok("PUT", "/api/projects/class-test/classes/15", {
            "name": "Sellsword",
            "baseStats": {"mov": 6},
        })
        self.assertEqual(updated["status"], "edited")
        self.assertEqual(updated["baseStats"]["mov"], 6)
        self.ok("POST", "/api/projects/class-test/build", {})
        hooks = json.loads((self.dir / "class-test" / "build" / "hooks.json").read_text(encoding="utf-8"))
        self.assertIn(15, hooks["custom_classes"])
        rom_bytes = (self.dir / "class-test" / "build" / "MyHack.gba").read_bytes()
        rec = build_rom.CLASS_TABLE + (15 - 1) * build_rom.CLASS_SIZE
        self.assertEqual(rom_bytes[rec + 0x12], 6)  # base Mov
        self.assertEqual(hooks["mechanics"]["footprints"], [])

        # A class footprint reaches the class catalog, the editor catalog and the ROM.
        for bad in ([4, 1], [0, 2], [2], "2x2"):
            self.ok("PUT", "/api/projects/class-test/classes/15", {"footprint": bad}, 400)
        updated = self.ok("PUT", "/api/projects/class-test/classes/15", {"footprint": [2, 2]})
        self.assertEqual(updated["footprint"], [2, 2])
        catalog = self.ok("GET", "/api/projects/class-test/catalog")
        self.assertEqual(next(c for c in catalog["classes"] if c["id"] == 15)["footprint"], [2, 2])
        self.ok("POST", "/api/projects/class-test/build", {})
        hooks = json.loads((self.dir / "class-test" / "build" / "hooks.json").read_text(encoding="utf-8"))
        self.assertEqual(hooks["mechanics"]["footprints"],
                         [{"character": 0, "class": 15, "width": 2, "height": 2}])
        self.assertTrue(any(h["kind"] == "footprint" for h in hooks["custom_hooks"]))

        reset = self.ok("DELETE", "/api/projects/class-test/classes/15")
        self.assertEqual(reset["status"], "vanilla")

    def test_battle_anim_pipeline(self):
        self.ok("POST", "/api/projects", {"name": "Banim", "template": "starter"}, 201)
        api = "/api/projects/banim/battle-anims"
        directory = self.dir / "banim" / "battle_anims"
        vanilla = self.ok("POST", f"{api}/1/export", {})
        for name in ("melee_attack.png", "melee_crit.png", "stand.png", "dodge.png", "palette.pal", "anim.json"):
            self.assertTrue((directory / "1" / name).is_file(), name)
        self.assertFalse((directory / "1" / "sheet.png").exists())
        self.assertEqual(vanilla["file"], "battle_anims/1/melee_attack.png")
        crit = self.ok("POST", f"{api}/1/export", {"mode": "melee_crit"})
        self.assertEqual(crit["file"], "battle_anims/1/melee_crit.png")
        self.ok("POST", f"{api}/1/export", {"mode": "nope"}, 400)
        self.assertIsInstance(vanilla["modes"]["melee_attack"]["strikeFrame"], int)

        # Export -> compile -> decode reproduces every frame pixel for pixel.
        anim = fe8_banim.load_anim(directory / "1")
        out = fe8_banim.compile_anim(anim)
        sheet_of = dict(out["relocations"])
        for mode, steps in enumerate(anim["modes"]):
            cells = [s[1] for s in steps if s[0] == "frame"]
            at, ordinal = out["modes"][mode], 0
            while (word := struct.unpack_from("<I", out["script"], at)[0]) != 0x80000000:
                if word >> 24 != 0x86:
                    at += 4
                    continue
                decoded = fe8_banim.render_oam(out["sheets"][sheet_of[at + 4]], out["oam_r"],
                                               struct.unpack_from("<I", out["script"], at + 8)[0])
                expected = {(x - anim["originX"], y - anim["originY"]): v
                            for y, row in enumerate(anim["cells"][cells[ordinal]])
                            for x, v in enumerate(row) if v}
                self.assertEqual(decoded, expected, f"mode {mode} frame {ordinal}")
                at, ordinal = at + 12, ordinal + 1

        # New id: edit pixels, durations, frame count and the strike frame.
        new = self.ok("POST", api, {"sourceAnimId": 1}, 201)
        self.assertEqual(new["id"], 202)
        folder = directory / "202"
        # Editing the attack sheet changes the attack only, not the crit.
        def mode_pictures(mode):
            loaded = fe8_banim.load_anim(folder)
            return [loaded["cells"][s[1]] for s in loaded["modes"][fe8_banim.MODE_NAMES.index(mode)]
                    if s[0] == "frame"]

        before = {mode: mode_pictures(mode) for mode in ("melee_attack", "melee_crit")}
        width, height, pixels, colours = fe8_banim._indexed_pixels((folder / "melee_attack.png").read_bytes())
        for y in range(20, 28):
            pixels[y * width + 120:y * width + 128] = bytes([5]) * 8
        (folder / "melee_attack.png").write_bytes(fe8_banim.encode_indexed_png(width, height, pixels, colours))
        self.assertNotEqual(mode_pictures("melee_attack"), before["melee_attack"])
        self.assertEqual(mode_pictures("melee_crit"), before["melee_crit"])
        attack = new["modes"]["melee_attack"]
        frames = [{**f, "duration": f["duration"] + 1} for f in attack["frames"]]
        frames.append({"frame": frames[-1]["frame"], "duration": 7})
        edited = self.ok("PUT", f"{api}/202", {"mode": "melee_attack", "frames": frames})
        self.assertEqual(edited["modes"]["melee_attack"]["frames"], frames)
        strike = attack["strikeFrame"] - 1
        edited = self.ok("PUT", f"{api}/202", {"mode": "melee_attack", "strikeFrame": strike})
        self.assertEqual(edited["modes"]["melee_attack"]["strikeFrame"], strike)
        preview = self.ok("GET", f"{api}/202/frames?mode=0")
        self.assertTrue(preview["custom"])
        self.assertEqual((len(preview["frames"]), preview["hitFrame"]), (len(frames), strike))

        self.ok("PUT", "/api/projects/banim/classes/2", {"battleAnims": {"0": 999}}, 400)
        updated = self.ok("PUT", "/api/projects/banim/classes/2", {"battleAnims": {"0": 202}})
        self.assertEqual(updated["battleAnims"][0]["animId"], 202)
        self.ok("DELETE", f"{api}/202", status=400)  # still assigned
        self.ok("POST", "/api/projects/banim/build", {})
        build = self.dir / "banim" / "build"
        hooks = json.loads((build / "hooks.json").read_text(encoding="utf-8"))
        self.assertEqual([a["id"] for a in hooks["custom_battle_anims"]], [1, 202])
        rom = (build / "MyHack.gba").read_bytes()
        base = Path(rom_assets.base_rom_path()).read_bytes()
        self.assertEqual(test_rom.apply_bps(base, (build / "MyHack.bps").read_bytes()), rom)

        table = [r for r in hooks["repointed"] if r["table"] == "gBattleAnimTable"]
        new_table = table[0]["new"] - build_rom.GBA
        self.assertNotIn(struct.pack("<I", build_rom.GBA + fe8_banim.TABLE), rom[:fe8_banim.TABLE_SITES_SCAN])
        entry = new_table + 201 * fe8_banim.ENTRY
        modes, script = [struct.unpack_from("<I", rom, entry + 12 + 4 * i)[0] - build_rom.GBA for i in range(2)]
        script = fe8_banim.unlz77(rom, script)
        steps = fe8_banim.read_script(script, struct.unpack_from("<I", rom, modes)[0])
        self.assertEqual([s[1] for s in steps if s[0] == "frame"], [f["duration"] for f in frames])
        self.assertEqual(rom[entry + fe8_banim.ENTRY:entry + 2 * fe8_banim.ENTRY], bytes(fe8_banim.ENTRY))
        record = build_rom.CLASS_TABLE + build_rom.CLASS_SIZE + 0x34
        defs = struct.unpack_from("<I", rom, record)[0] - build_rom.GBA
        self.assertEqual(struct.unpack_from("<H", rom, defs + 2)[0], 202)

        # Hand edits to a front mode alone: the back layer follows (it would hang otherwise).
        original = self.ok("POST", f"{api}/3/export", {})
        folder3 = directory / "3"
        pristine = (folder3 / "anim.json").read_text(encoding="utf-8")
        info = json.loads(pristine)

        def back_pictures():
            loaded = fe8_banim.load_anim(folder3)
            return [loaded["cells"][s[1]] for s in loaded["modes"][1] if s[0] == "frame"]

        old = back_pictures()
        for mode in ("melee_attack", "melee_crit"):
            steps = info["modes"][mode]
            for step in [s for s in steps if "frame" in s][:6]:
                step["duration"] += 10
            at = next(i for i, s in enumerate(steps) if "frame" in s)
            steps[at:at] = [{"frame": steps[at]["frame"], "duration": 2} for _ in range(4)]
        fe8_banim.save_info(folder3, info)
        synced = fe8_banim.load_anim(folder3)["modes"]
        for front, back in fe8_banim.LAYERED:
            self.assertEqual(fe8_banim._timing_hash(synced[front]), fe8_banim._timing_hash(synced[back]))
        self.assertEqual(back_pictures()[4:], old)  # inserted frames do not shift the back pictures

        # Timing edited in a back mode only cannot be honoured: say so.
        info = json.loads(pristine)
        next(s for s in info["modes"]["melee_attack_back"] if "frame" in s)["duration"] += 5
        fe8_banim.save_info(folder3, info)
        with self.assertRaisesRegex(fe8_banim.BanimError, "melee_attack_back.*melee_attack instead"):
            fe8_banim.load_anim(folder3)
        (folder3 / "anim.json").write_text(pristine, encoding="utf-8")

        # The Class Editor can end an attack before its old hit frame; the hit moves along.
        attack = original["modes"]["melee_attack"]
        short = attack["frames"][:attack["strikeFrame"]]
        edited = self.ok("PUT", f"{api}/3", {"mode": "melee_attack", "frames": short})
        self.assertEqual(edited["modes"]["melee_attack"]["strikeFrame"], len(short) - 1)
        fe8_banim.compile_anim(fe8_banim.load_anim(folder3))
        self.ok("DELETE", f"{api}/3")

        # A strike moved ahead of the hit command would freeze the game: refuse it.
        text = (folder / "anim.json").read_text(encoding="utf-8")
        info = json.loads(text)
        for step in info["modes"]["melee_attack"]:
            step.pop("strike", None)
        next(s for s in info["modes"]["melee_attack"] if "frame" in s)["strike"] = True
        fe8_banim.save_info(folder, info)
        status, data = self.request("POST", "/api/projects/banim/build", {})
        self.assertNotEqual(status, 200)
        self.assertIn("strike frame", data["error"])

    def test_battle_anim_single_sheet_still_supported(self):
        self.ok("POST", "/api/projects", {"name": "Legacy", "template": "starter"}, 201)
        api = "/api/projects/legacy/battle-anims"
        self.ok("POST", f"{api}/1/export", {})
        folder = self.dir / "legacy" / "battle_anims" / "1"
        anim = fe8_banim.load_anim(folder)
        expected = fe8_banim.compile_anim(anim)

        # Rewrite it in the older layout: one sheet.png shared by every mode.
        info = json.loads((folder / "anim.json").read_text(encoding="utf-8"))
        del info["sheets"], info["exportedLayers"]
        info["sheet"] = "sheet.png"
        for name, steps in zip(fe8_banim.MODE_NAMES, anim["modes"]):
            numbers = iter(s[1] for s in steps if s[0] == "frame")
            for step in info["modes"][name]:
                if "frame" in step:
                    step["frame"] = next(numbers)
        fe8_banim.save_info(folder, info)
        width = anim["frameWidth"]
        pixels = b"".join(row for cell in anim["cells"] for row in cell)
        colours = [fe8_banim.rgb(c) for c in anim["palette"][:16]]
        (folder / "sheet.png").write_bytes(fe8_banim.encode_indexed_png(
            width, anim["frameHeight"] * len(anim["cells"]), pixels, colours))
        for name in fe8_banim.MODE_NAMES:
            (folder / f"{name}.png").unlink(missing_ok=True)

        result = fe8_banim.compile_anim(fe8_banim.load_anim(folder))
        for key in ("sheets", "oam_r", "oam_l", "script", "palette"):
            self.assertEqual(result[key], expected[key], key)
        summary = self.ok("POST", f"{api}/1/export", {"mode": "melee_crit"})
        self.assertEqual((summary["file"], summary["sheets"]), ("battle_anims/1/sheet.png", {}))

    def test_battle_anim_preview_composites_back_layer(self):
        self.ok("POST", "/api/projects", {"name": "Layers", "template": "starter"}, 201)
        api = "/api/projects/layers/battle-anims"
        render = rom_assets.battle_anim_frames.__wrapped__
        for mode in (0, 2):
            both = render(1, "player", mode)
            with mock.patch.object(fe8_banim, "LAYERED", ()):
                front = render(1, "player", mode)
            self.assertNotEqual([both["images"][f["image"]] for f in both["frames"]],
                                [front["images"][f["image"]] for f in front["frames"]], f"vanilla mode {mode}")

        self.ok("POST", f"{api}/1/export", {})
        for mode in (0, 2):
            both = self.ok("GET", f"{api}/1/frames?mode={mode}")
            self.assertTrue(both["custom"])
            with mock.patch.object(fe8_banim, "LAYERED", ()):
                front = self.ok("GET", f"{api}/1/frames?mode={mode}")
            self.assertNotEqual([both["images"][f["image"]] for f in both["frames"]],
                                [front["images"][f["image"]] for f in front["frames"]], f"custom mode {mode}")

    def test_vanilla_preview_draws_affine_sprites(self):
        self.ok("POST", "/api/projects", {"name": "Spin", "template": "starter"}, 201)
        api = "/api/projects/spin/battle-anims"

        def pixels(result):
            # RGBA of every step; fully transparent pixels compare equal whatever their colour.
            decoded = []
            for url in result["images"]:
                rgba = bytearray(fe8_gfx.decode_png(base64.b64decode(url.split(",", 1)[1]))[2])
                for at in range(0, len(rgba), 4):
                    if not rgba[at + 3]:
                        rgba[at:at + 3] = b"\0\0\0"
                decoded.append(bytes(rgba))
            return [decoded[f["image"]] for f in result["frames"]]

        # Anim 11 (Mercenary sword) spins the fighter with rotated/scaled sprites.
        vanilla = {mode: pixels(rom_assets.battle_anim_frames(11, "player", mode)) for mode in (0, 2)}
        for ordinal in (8, 9, 11, 12):
            self.assertTrue(any(vanilla[0][ordinal][3::4]), f"attack frame {ordinal} is empty")
        self.ok("POST", f"{api}/11/export", {})
        for mode in (0, 2):
            custom = self.ok("GET", f"{api}/11/frames?mode={mode}")
            self.assertTrue(custom["custom"])
            self.assertEqual(vanilla[mode], pixels(custom), f"mode {mode}")

    def test_tile_anim_pipeline(self):
        self.ok("POST", "/api/projects", {"name": "Water", "template": "starter"}, 201)
        api = "/api/projects/water/tile-anims"
        root = self.dir / "water" / "tile_anims"
        data = Path(rom_assets.base_rom_path()).read_bytes()
        self.assertEqual(fe8_tileanim.tilesets(data),
                         [{k: t[k] for k in ("id", "obj1", "obj2", "palette", "config", "chapters")}
                          for t in rom_assets.tilesets()])
        listing = self.ok("GET", api)
        self.assertEqual(listing["anims"], [])
        self.assertEqual([v["objAnimId"] for v in listing["vanilla"]], [5, 18, 28, 125, 211])
        self.assertEqual(listing["tilesets"][0]["objAnimIds"][0]["objAnimId"], 5)

        vanilla = self.ok("GET", f"{api}/frames?tileset=1&objAnimId=5")
        self.assertEqual((len(vanilla["frames"]), vanilla["tilesPerFrame"]), (16, 128))
        preview = self.ok("GET", f"{api}/preview?tileset=1")
        self.assertEqual((preview["objAnimId"], preview["source"], len(preview["frames"])), (5, None, 16))
        self.assertTrue(preview["metatiles"])

        exported = self.ok("POST", f"{api}/export", {"objAnimId": 5, "tileset": 1})
        self.assertEqual((exported["id"], exported["target"], exported["error"]),
                         ("anim5", {"objAnimId": 5}, None))
        self.assertEqual([g for _, g in fe8_tileanim.load(root / "anim5")[1]],
                         [g for _, g in fe8_tileanim.vanilla_frames(data, 5)])

        # Durations, palette bank and adding/removing frames.
        edited = self.ok("PUT", f"{api}/anim5", {"frames": [
            {"from": 3, "duration": 12}, {"from": 0, "duration": 34}]})
        self.assertEqual(edited["frames"], [{"duration": 12}, {"duration": 34}])
        frames = fe8_tileanim.load(root / "anim5")[1]
        self.assertEqual(frames[0][1], fe8_tileanim.vanilla_frames(data, 5)[3][1])
        grown = self.ok("PUT", f"{api}/anim5", {"frames": edited["frames"] + [{"duration": 9}]})
        self.assertEqual(len(grown["frames"]), 3)
        self.assertEqual(self.ok("PUT", f"{api}/anim5", {"paletteBank": 3})["paletteBank"], 3)
        self.assertEqual(fe8_tileanim.load(root / "anim5")[1][0], frames[0])  # indices survive
        before = (root / "anim5" / "tileanim.json").read_bytes()
        for bad in ({"frames": []}, {"frames": [{"duration": 1}]}, {"paletteBank": 10},
                    {"target": {"objAnimId": 6}}, {"target": {"tileset": 99}}, {"tilesPerFrame": 32},
                    {"frames": [{"duration": 5, "from": 7}]}):
            status, _ = self.request("PUT", f"{api}/anim5", bad)
            self.assertIn(status, (400, 404), bad)
            self.assertEqual((root / "anim5" / "tileanim.json").read_bytes(), before, bad)

        # New custom animations: a clone, and one from a tileset without animation.
        clone = self.ok("POST", api, {"id": "falls", "clone": "anim5", "tileset": 1}, 201)
        self.assertEqual((clone["target"], len(clone["frames"])), (None, 3))
        fresh = self.ok("POST", api, {"id": "torch", "tileset": 4}, 201)
        self.assertEqual((fresh["tilesPerFrame"], len(fresh["frames"]), fresh["error"]), (64, 2, None))
        self.assertEqual(self.request("POST", api, {"id": "falls", "tileset": 1})[0], 400)
        self.assertEqual(self.request("POST", api, {"id": "anim9", "tileset": 1})[0], 400)
        self.ok("PUT", f"{api}/torch", {"target": {"objAnimId": 5}})
        anims = {a["id"]: a for a in self.ok("GET", api)["anims"]}
        self.assertIsNone(anims["anim5"]["target"])  # one animation per target
        self.ok("PUT", f"{api}/falls", {"target": {"tileset": 1}})
        preview = self.ok("GET", f"{api}/preview?tileset=1&chapter=0")
        self.assertEqual((preview["source"], len(preview["frames"])), ("falls", 3))

        # The sheet decides the frame count, and it can be opened in the editor.
        info, frames = fe8_tileanim.load(root / "falls")
        fe8_tileanim.write_sheet(root / "falls", [g for _, g in frames] * 2, info["colors"])
        anims = {a["id"]: a for a in self.ok("GET", api)["anims"]}
        self.assertEqual([f["duration"] for f in anims["falls"]["frames"]], [12, 34, 9, 9, 9, 9])
        with mock.patch("assets._open_file_in_aseprite", return_value={"opened": True}) as opened:
            self.ok("POST", "/api/projects/water/assets/open", {"file": "tile_anims/falls/sheet.png"})
        self.assertEqual(opened.call_args[0][0].name, "sheet.png")

        self.ok("POST", "/api/projects/water/build", {})
        hooks = json.loads((self.dir / "water" / "build" / "hooks.json").read_text(encoding="utf-8"))
        self.assertEqual({a["id"]: a.get("assetId") for a in hooks["custom_tile_anims"]},
                         {"anim5": None, "falls": 236, "torch": 5})

        for anim_id in ("anim5", "falls", "torch"):
            self.ok("DELETE", f"{api}/{anim_id}")
        self.assertEqual(self.ok("GET", api)["anims"], [])
        self.assertIsNone(self.ok("GET", f"{api}/preview?tileset=1")["source"])

    def test_custom_tileset_pipeline(self):
        slug = self.ok("POST", "/api/projects", {"name": "Tiles", "template": "starter"}, 201)["slug"]
        api = f"/api/projects/{slug}/tilesets"
        vanilla = self.ok("GET", "/api/tilesets")
        sheet = self.assert_png("/api/tilesets/1.png", (512, 512))

        clone = self.ok("POST", f"{api}/1/clone", {"name": "Lava"}, 201)
        number = len(vanilla) + 1
        self.assertEqual((clone["id"], clone["name"], clone["custom"], clone["sourceTilesetId"]),
                         (number, "Lava", True, 1))
        self.assertEqual(clone["files"], {"obj1": f"custom_tilesets/{number}/obj1.png"})
        listed = self.ok("GET", api)
        self.assertEqual([t["id"] for t in listed], list(range(1, number + 1)))
        entry = listed[-1]
        self.assertNotIn(entry["obj1"], [t["obj1"] for t in vanilla])
        self.assertEqual(self.assert_png(f"{api}/{number}.png", (512, 512)),
                         self.assert_png(f"{api}/1.png", (512, 512)))
        self.assertTrue(self.ok("GET", f"{api}/{number}/brushes"))
        self.assertIsNotNone(self.ok("GET", f"/api/projects/{slug}/tile-anims/preview?tileset={number}"))

        # Editing the clone's sheet changes only the clone.
        path = self.dir / slug / clone["files"]["obj1"]
        width, height, pixels, colours = fe8_banim._indexed_pixels(path.read_bytes())
        pixels = bytearray((p + 1) % 16 for p in pixels)
        path.write_bytes(fe8_banim.encode_indexed_png(width, height, pixels, colours))
        edited = self.assert_png(f"{api}/{number}.png", (512, 512))
        self.assertNotEqual(edited, sheet)
        self.assertEqual(self.assert_png(f"/api/tilesets/{number}.png?project={slug}", (512, 512)), edited)
        self.assertEqual(self.assert_png(f"{api}/1.png", (512, 512)), sheet)

        # Preview bank recolours the sheet and keeps its indices; rename; palette of its own.
        changed = self.ok("PUT", f"{api}/{number}/graphics", {"previewBank": 4, "name": "Magma"})
        self.assertEqual((changed["previewBank"], changed["name"]), (4, "Magma"))
        self.assertEqual(fe8_banim._indexed_pixels(path.read_bytes())[2], pixels)
        self.assertEqual(self.assert_png(f"{api}/{number}.png", (512, 512)), edited)
        palette = self.ok("GET", f"/api/projects/{slug}/tileset-palettes/{number}")
        self.ok("PUT", f"/api/projects/{slug}/tileset-palettes/{number}", {"colors": ["#ff0000", "#00ff00", "#0000ff", "#ffff00"] * 40})
        self.assertNotEqual(self.assert_png(f"{api}/{number}.png", (512, 512)), edited)
        self.assertEqual(self.assert_png(f"{api}/1.png", (512, 512)), sheet)
        self.ok("PUT", f"/api/projects/{slug}/tileset-palettes/{number}", {"colors": palette["vanilla"]})

        # A map on the clone builds; it cannot be deleted while used.
        game_map = self.ok("GET", f"/api/projects/{slug}/maps/ch01")
        own = game_map["tileset"]
        game_map["tileset"] = {k: entry[k] for k in ("obj1", "obj2", "palette", "config")}
        self.ok("PUT", f"/api/projects/{slug}/maps/ch01", game_map)
        self.ok("POST", f"/api/projects/{slug}/build", {})
        hooks = json.loads((self.dir / slug / "build" / "hooks.json").read_text(encoding="utf-8"))
        self.assertEqual([(t["id"], t["chapters"]) for t in hooks["custom_tilesets"]], [(number, ["ch01"])])
        status, data = self.request("DELETE", f"{api}/{number}/graphics")
        self.assertEqual(status, 400)
        self.assertIn("ch01", data["error"])
        game_map["tileset"] = own
        self.ok("PUT", f"/api/projects/{slug}/maps/ch01", game_map)
        self.ok("DELETE", f"{api}/{number}/graphics")
        self.assertEqual(len(self.ok("GET", api)), len(vanilla))

        # In place: the export of a shared sheet is one file, and reset restores vanilla.
        self.assertEqual(self.request("POST", f"{api}/1/export", {"sheet": "obj2"})[0], 400)
        exported = self.ok("POST", f"{api}/1/export", {"sheet": "obj1"})
        with mock.patch("assets._open_file_in_aseprite", return_value={"opened": True}):
            self.ok("POST", f"/api/projects/{slug}/assets/open", {"file": exported["file"]})
        shared = self.ok("GET", f"{api}/1/graphics")["shared"]["obj1"]
        self.assertEqual(self.ok("POST", f"{api}/{shared[0]}/export", {"sheet": "obj1"})["file"],
                         exported["file"])
        # Changing the bank from a tileset that shares the sheet recolours that sheet.
        path = self.dir / slug / exported["file"]
        before = fe8_banim._indexed_pixels(path.read_bytes())
        bank = (self.ok("GET", f"{api}/{shared[0]}/graphics")["previewBank"] + 1) % 5
        changed = self.ok("PUT", f"{api}/{shared[0]}/graphics", {"previewBank": bank})
        self.assertEqual(changed["previewBank"], bank)
        self.assertEqual(self.ok("GET", f"{api}/1/graphics")["previewBank"], bank)
        after = fe8_banim._indexed_pixels(path.read_bytes())
        self.assertEqual(after[2], before[2])
        self.assertNotEqual(after[3], before[3])
        for url, cache in ((f"/api/tilesets/1.png?project={slug}", "no-store"),
                           ("/api/tilesets/1.png", "max-age=3600")):
            connection = http.client.HTTPConnection(*self.server.server_address, timeout=60)
            self.addCleanup(connection.close)
            connection.request("GET", url)
            self.assertEqual(connection.getresponse().getheader("Cache-Control"), cache)
        self.ok("DELETE", f"{api}/{shared[0]}/graphics")
        self.assertIsNone(self.ok("GET", f"{api}/1/graphics")["files"]["obj1"])

    def test_effect_pipeline(self):
        self.ok("POST", "/api/projects", {"name": "Fx", "template": "starter"}, 201)
        api = "/api/projects/fx/effects"
        directory = self.dir / "fx" / "effects"
        listing = self.ok("GET", api)
        self.assertEqual((listing["effects"], [t["id"] for t in listing["templates"]]), ([], ["warp", "fire", "fire-hit"]))
        base = Path(rom_assets.base_rom_path()).read_bytes()

        # Vanilla export -> compile reproduces every frame pixel for pixel.
        for template in ("warp", "fire", "fire-hit"):
            exported = self.ok("POST", f"{api}/{template}/export", {})
            self.assertEqual((exported["target"], exported["error"]), (template, None))
            for name in ("sheet.png", "palette.pal", "effect.json"):
                self.assertTrue((directory / template / name).is_file(), name)
            effect = fe8_effects.load_effect(directory / template)
            tiles, maps = fe8_effects.compile_effect(effect)
            spec = fe8_effects.TEMPLATES[template]
            width, height = spec["frameWidth"], spec["frameHeight"]
            images, cells, _, _ = fe8_effects._vanilla(base, template)
            self.assertEqual((len(maps), len(tiles)), (len(cells), len(cells)))
            for data, entries, img, vanilla in zip(tiles, maps, images, cells):
                got, expected = bytearray(width * height), bytearray(width * height)
                fe8_effects._draw(got, width, 0, 0, data, entries, width // 8, height // 8)
                fe8_effects._draw(expected, width, 0, 0, img, vanilla, width // 8, height // 8)
                self.assertEqual(got, expected, template)

        # A new custom effect is a draft until it takes over a target.
        new = self.ok("POST", api, {"id": "big-fire", "template": "fire"}, 201)
        self.assertEqual((new["target"], new["frameCount"]), (None, 12))
        self.ok("POST", api, {"id": "big-fire", "template": "fire"}, 400)
        self.ok("POST", api, {"id": "../x", "template": "fire"}, 400)
        self.ok("POST", api, {"id": "warp", "template": "fire"}, 400)
        self.ok("GET", f"{api}/missing", status=404)
        taken = self.ok("PUT", f"{api}/big-fire", {"target": "fire"})
        self.assertEqual(taken["target"], "fire")
        self.assertIsNone(self.ok("GET", f"{api}/fire")["target"])
        self.ok("PUT", f"{api}/big-fire", {"target": "warp"}, 400)
        self.ok("PUT", f"{api}/big-fire", {"hitFrame": 99}, 400)
        self.ok("PUT", f"{api}/big-fire", {"blend": {"mode": "nope"}}, 400)

        # Edit pixels, timing, impact, blend and sound; all of it reaches the ROM.
        folder = directory / "big-fire"
        width, height, pixels, colours = fe8_banim._indexed_pixels((folder / "sheet.png").read_bytes())
        for y in range(16, 32):
            pixels[y * width + 16:y * width + 32] = bytes([7]) * 16
        (folder / "sheet.png").write_bytes(fe8_banim.encode_indexed_png(width, height, pixels, colours))
        sequence = [{"frame": i, "duration": 4} for i in range(12)]
        self.ok("PUT", f"{api}/big-fire", {"sequences": {"cast": sequence}, "hitDelay": 10,
                                           "blend": {"mode": "alpha", "eva": 12, "evb": 8},
                                           "sfx": {"start": 200, "hit": None}})
        preview = self.ok("GET", f"{api}/big-fire/frames?variant=near")
        self.assertEqual((len(preview["frames"]), preview["width"], preview["height"]), (12, 240, 160))
        self.ok("GET", f"{api}/big-fire/frames?variant=nope", status=400)

        self.ok("POST", "/api/projects/fx/build", {})
        build = self.dir / "fx" / "build"
        rom = (build / "MyHack.gba").read_bytes()
        self.assertEqual(test_rom.apply_bps(base, (build / "MyHack.bps").read_bytes()), rom)
        hooks = json.loads((build / "hooks.json").read_text(encoding="utf-8"))
        built = {e["id"]: e for e in hooks["custom_effects"]}
        self.assertEqual((built["big-fire"]["hitTick"], built["fire"]["target"]), (54, None))

        def target(at):
            return struct.unpack_from("<I", rom, at)[0] - build_rom.GBA

        spec = fe8_effects.TEMPLATES["fire"]
        tiles, maps = fe8_effects.compile_effect(fe8_effects.load_effect(folder))
        self.assertEqual(fe8_banim.unlz77(rom, target(spec["img"])), tiles[0])
        far = target(spec["tsa_tables"]["far"])
        self.assertEqual(fe8_banim.unlz77(rom, target(far + 44)), struct.pack("<600H", *maps[23]))
        self.assertEqual(struct.unpack_from("<4H", rom, target(spec["lut"])), (0, 4, 1, 4))
        self.assertEqual((rom[0x5DB7A], rom[0x5DB8E], rom[0x5DBBC]), (54, 62, 200))
        self.assertEqual(rom[0x5DC0C:0x5DC10], fe8_effects.NOP * 2)  # silent hit
        self.assertEqual((rom[0x5DC20], rom[0x5DC24:0x5DC28]), (0xF8, base[0x5DC24:0x5DC28]))  # Elfire kept

        # The cast background must be over before the hit background takes over its tiles.
        def cast(*durations):
            return {"cast": [{"frame": 0, "duration": d} for d in durations]}

        for body in ({"sequences": cast(*[8] * 12), "hitFrame": 6, "hitDelay": 0},
                     {"sequences": cast(*[40] * 12), "hitFrame": 2, "hitDelay": 0},
                     {"sequences": cast(20, 20), "hitFrame": 1, "hitDelay": 22}):  # 40 ticks, hit at 42
            status, data = self.request("PUT", f"{api}/big-fire", body)
            self.assertEqual(status, 400, body)
            self.assertIn("cast sequence", data["error"])
        self.ok("PUT", f"{api}/big-fire", {"sequences": cast(20, 20), "hitFrame": 1, "hitDelay": 23})
        self.ok("PUT", f"{api}/big-fire", {"sfx": {"hitElfire": 201}, "sequences": cast(*[4] * 12),
                                           "hitFrame": 11, "hitDelay": 10})

        # The hit flash has its own tiles per frame, a blend override and a length limit.
        flash = directory / "fire-hit"
        steps = self.ok("GET", f"{api}/fire-hit")["sequences"]["hit"]
        self.assertEqual((len(steps), self.ok("GET", f"{api}/fire-hit/frames")["hitFrame"]), (21, None))
        self.ok("PUT", f"{api}/fire-hit", {"sequences": {"hit": [{"frame": 0, "duration": 32}]}}, 400)
        self.ok("PUT", f"{api}/fire-hit", {"blend": {"mode": "alpha", "eva": 9, "evb": 7}})
        self.ok("POST", "/api/projects/fx/build", {})
        rom = (self.dir / "fx" / "build" / "MyHack.gba").read_bytes()
        self.assertEqual(rom[0x5DC20], 201)
        hit = fe8_effects.TEMPLATES["fire-hit"]
        tiles = fe8_effects.compile_effect(fe8_effects.load_effect(flash))[0]
        table = target(hit["img_table"])
        for frame in (0, 20):
            self.assertEqual(fe8_banim.unlz77(rom, target(table + 4 * frame)), tiles[frame])
        helper = target(hit["loop"]) - 1
        self.assertEqual(struct.unpack_from("<I", rom, helper + 52)[0], 0x0805DE75)

        # Hand-edited files stay listable, and a broken neighbour does not block an export.
        saved = (folder / "effect.json").read_text(encoding="utf-8")
        info = json.loads(saved)
        del info["sequences"], info["target"]
        info["blend"] = 3
        (folder / "effect.json").write_text(json.dumps(info), encoding="utf-8")
        broken = self.ok("GET", f"{api}/big-fire")
        self.assertEqual(broken["sequences"], {})
        self.assertNotIn("blend", broken)
        self.assertIn("sequences", broken["error"])
        self.ok("POST", f"{api}/big-fire/export", {"overwrite": True})
        (folder / "effect.json").write_text("{", encoding="utf-8")
        self.ok("POST", f"{api}/warp/export", {"overwrite": True})
        self.ok("PUT", f"{api}/warp", {"target": "warp"})
        (folder / "effect.json").write_text(saved, encoding="utf-8")
        warp = fe8_effects.TEMPLATES["warp"]
        self.assertNotEqual(rom[warp["img"]:warp["img"] + 4], base[warp["img"]:warp["img"] + 4])

        # A broken sheet is reported in the listing and stops the build.
        (folder / "sheet.png").write_bytes(fe8_banim.encode_indexed_png(8, 8, bytearray(64), colours))
        self.assertIn("sheet.png", self.ok("GET", f"{api}/big-fire")["error"])
        status, data = self.request("POST", "/api/projects/fx/build", {})
        self.assertNotEqual(status, 200)
        self.assertIn("effects/big-fire", data["error"])
        self.ok("DELETE", f"{api}/big-fire")
        self.ok("DELETE", f"{api}/big-fire", status=404)


if __name__ == "__main__":
    unittest.main(verbosity=2)
