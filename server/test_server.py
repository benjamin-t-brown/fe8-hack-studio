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
        self.assertEqual([m["id"] for m in catalog["maps"]], ["ch01", "m2"])
        self.assertGreater(len(catalog["sprites"]), 100)

    def test_starter_project_builds(self):
        self.ok("POST", "/api/projects", {"name": "S", "template": "starter"}, 201)
        out = self.dir / "out"
        result = subprocess.run(
            [sys.executable, str(SERVER.parent / "tools" / "build_rom.py"),
             "--base-rom", rom_assets.base_rom_path(), "--project", str(self.dir / "s"),
             "--out", str(out)], capture_output=True, text=True, timeout=300)
        self.assertEqual(result.returncode, 0, result.stderr)
        shutil.rmtree(out)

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
