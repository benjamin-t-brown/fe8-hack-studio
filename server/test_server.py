#!/usr/bin/env python3
"""API tests: python server/test_server.py (needs the clean FE8 US ROM, see FE8_US_ROM)."""
import http.client
import json
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
import zlib
from pathlib import Path

SERVER = Path(__file__).resolve().parent
sys.path.insert(0, str(SERVER))
import app  # noqa: E402
import build_rom  # noqa: E402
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
        width, height = struct.unpack(">II", data[16:24])
        self.assertEqual((width, height), size, path)
        length = struct.unpack(">I", data[33:37])[0]
        self.assertEqual(data[37:41], b"IDAT", path)
        raw = zlib.decompress(data[41:41 + length])
        stride = width * 4 + 1
        pixels = [raw[at:at + 4] for y in range(height)
                  for at in range(y * stride + 1, (y + 1) * stride, 4)]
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
