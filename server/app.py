#!/usr/bin/env python3
"""FE8 Hack Studio local API server (standard library only)."""
import argparse
import json
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
import projects  # noqa: E402
import rom_assets  # noqa: E402

HOST, PORT = "127.0.0.1", 8765
MAX_BODY = 4 * 1024 * 1024
LOCAL_HOSTS = {"127.0.0.1", "localhost"}
ROM_TYPE = "application/octet-stream"

SLUG = r"(?P<slug>[^/]+)"
KEY = r"(?P<key>[^/]+)"
NUM = r"(?P<num>\d{1,5})"
EFFECT = r"(?P<effect>[a-z0-9_-]{1,32})"


def image(data):
    return 200, "image/png", data


def reply(data, status=200):
    return status, "application/json", json.dumps(data).encode("utf-8")


def number(query, key):
    """An optional non-negative integer query parameter."""
    value = query.get(key)
    if value is None:
        return None
    if not re.fullmatch(r"\d{1,5}", value):
        raise projects.ProjectError(f"{key} must be a number")
    return int(value)


def fields(body):
    return projects.require_object(body)


ROUTES = [(method, re.compile(pattern), handler) for method, pattern, handler in [
    ("GET", r"/api/settings", lambda s, m, q, b: reply(s.get_studio_settings())),
    ("PUT", r"/api/settings", lambda s, m, q, b: reply(s.put_studio_settings(b))),
    ("POST", r"/api/settings/install-aseprite-palettes", lambda s, m, q, b: reply(
        s.install_aseprite_palettes())),
    ("POST", r"/api/settings/install-paintdotnet-palettes", lambda s, m, q, b: reply(
        s.install_paintdotnet_palettes())),
    ("GET", r"/api/projects", lambda s, m, q, b: reply(s.list())),
    ("POST", r"/api/projects", lambda s, m, q, b: reply(
        s.create(fields(b).get("name"), b.get("template", "vanilla")), 201)),
    ("POST", rf"/api/projects/{SLUG}/duplicate", lambda s, m, q, b: reply(
        s.duplicate(m["slug"], fields(b).get("name")), 201)),
    ("GET", rf"/api/projects/{SLUG}", lambda s, m, q, b: reply(s.summary(m["slug"]))),
    ("PUT", rf"/api/projects/{SLUG}", lambda s, m, q, b: reply(s.update_metadata(m["slug"], b))),
    ("DELETE", rf"/api/projects/{SLUG}", lambda s, m, q, b: reply(
        s.delete(m["slug"]) or {"deleted": m["slug"]})),
    ("GET", rf"/api/projects/{SLUG}/state", lambda s, m, q, b: reply(s.get_state(m["slug"]))),
    ("PUT", rf"/api/projects/{SLUG}/state", lambda s, m, q, b: reply(s.put_state(m["slug"], b))),
    ("GET", rf"/api/projects/{SLUG}/folders", lambda s, m, q, b: reply(s.get_folders(m["slug"]))),
    ("PUT", rf"/api/projects/{SLUG}/folders", lambda s, m, q, b: reply(s.put_folders(m["slug"], b))),
    ("GET", rf"/api/projects/{SLUG}/(?P<group>chapters|maps)/{KEY}", lambda s, m, q, b: reply(
        s.get_document(m["slug"], m["group"], m["key"]))),
    ("PUT", rf"/api/projects/{SLUG}/(?P<group>chapters|maps)/{KEY}", lambda s, m, q, b: reply(
        s.put_document(m["slug"], m["group"], m["key"], b))),
    ("GET", rf"/api/projects/{SLUG}/catalog", lambda s, m, q, b: reply(
        s.catalog(m["slug"], rom_assets.catalog()))),
    ("GET", rf"/api/projects/{SLUG}/(?P<group>units|items)", lambda s, m, q, b: reply(
        s.get_data(m["slug"], m["group"]))),
    ("PUT", rf"/api/projects/{SLUG}/(?P<group>units|items)", lambda s, m, q, b: reply(
        s.put_data(m["slug"], m["group"], b))),
    ("GET", rf"/api/projects/{SLUG}/campaign", lambda s, m, q, b: reply(s.get_campaign(m["slug"]))),
    ("PUT", rf"/api/projects/{SLUG}/campaign", lambda s, m, q, b: reply(s.put_campaign(m["slug"], b))),
    ("GET", rf"/api/projects/{SLUG}/item-catalog", lambda s, m, q, b: reply(
        s.item_catalog(m["slug"], rom_assets.catalog()["items"]))),
    ("POST", rf"/api/projects/{SLUG}/items", lambda s, m, q, b: reply(
        s.create_item(m["slug"], b, rom_assets.catalog()["items"]), 201)),
    ("PUT", rf"/api/projects/{SLUG}/items/{NUM}", lambda s, m, q, b: reply(
        s.put_item(m["slug"], int(m["num"]), b, rom_assets.catalog()["items"]))),
    ("DELETE", rf"/api/projects/{SLUG}/items/{NUM}", lambda s, m, q, b: reply(
        s.delete_item(m["slug"], int(m["num"]), rom_assets.catalog()["items"]))),
    ("GET", rf"/api/projects/{SLUG}/character-catalog", lambda s, m, q, b: reply(
        s.character_catalog(m["slug"], rom_assets.catalog()["characters"]))),
    ("POST", rf"/api/projects/{SLUG}/characters", lambda s, m, q, b: reply(
        s.create_character(m["slug"], b, rom_assets.catalog()["characters"]), 201)),
    ("PUT", rf"/api/projects/{SLUG}/characters/{NUM}", lambda s, m, q, b: reply(
        s.put_character(m["slug"], int(m["num"]), b, rom_assets.catalog()["characters"]))),
    ("DELETE", rf"/api/projects/{SLUG}/characters/{NUM}", lambda s, m, q, b: reply(
        s.delete_character(m["slug"], int(m["num"]), rom_assets.catalog()["characters"]))),
    ("GET", rf"/api/projects/{SLUG}/class-catalog", lambda s, m, q, b: reply(
        s.class_catalog(m["slug"], rom_assets.catalog()["classes"]))),
    ("PUT", rf"/api/projects/{SLUG}/classes/{NUM}", lambda s, m, q, b: reply(
        s.put_class(m["slug"], int(m["num"]), b, rom_assets.catalog()["classes"]))),
    ("DELETE", rf"/api/projects/{SLUG}/classes/{NUM}", lambda s, m, q, b: reply(
        s.delete_class(m["slug"], int(m["num"]), rom_assets.catalog()["classes"]))),
    ("GET", rf"/api/projects/{SLUG}/scripts", lambda s, m, q, b: reply(s.list_scripts(m["slug"]))),
    ("GET", rf"/api/projects/{SLUG}/scripts/catalog", lambda s, m, q, b: reply(
        s.script_catalog(m["slug"], q.get("name")))),
    ("POST", rf"/api/projects/{SLUG}/scripts/lint", lambda s, m, q, b: reply(s.lint_script(m["slug"], b))),
    ("GET", rf"/api/projects/{SLUG}/scripts/{KEY}", lambda s, m, q, b: reply(
        s.get_script(m["slug"], m["key"]))),
    ("PUT", rf"/api/projects/{SLUG}/scripts/{KEY}", lambda s, m, q, b: reply(
        s.put_script(m["slug"], m["key"], b))),
    ("DELETE", rf"/api/projects/{SLUG}/scripts/{KEY}", lambda s, m, q, b: reply(
        s.delete_script(m["slug"], m["key"]))),
    ("GET", rf"/api/projects/{SLUG}/assets", lambda s, m, q, b: reply(s.list_assets(m["slug"]))),
    ("POST", rf"/api/projects/{SLUG}/portraits", lambda s, m, q, b: reply(
        s.import_portrait(m["slug"], b), 201)),
    ("DELETE", rf"/api/projects/{SLUG}/portraits/{NUM}", lambda s, m, q, b: reply(
        s.delete_portrait(m["slug"], int(m["num"])))),
    ("POST", rf"/api/projects/{SLUG}/portraits/{NUM}/export", lambda s, m, q, b: reply(
        s.export_portrait_sheet(m["slug"], int(m["num"])))),
    ("GET", rf"/api/projects/{SLUG}/portraits/{NUM}\.png", lambda s, m, q, b: image(
        s.portrait_png(m["slug"], int(m["num"]), q.get("mini") == "1"))),
    ("POST", rf"/api/projects/{SLUG}/portraits/{NUM}/clone", lambda s, m, q, b: reply(
        s.clone_portrait(m["slug"], int(m["num"]), b), 201)),
    ("POST", rf"/api/projects/{SLUG}/portraits/{NUM}/mini", lambda s, m, q, b: reply(
        s.import_portrait_mini(m["slug"], int(m["num"]), b))),
    ("POST", rf"/api/projects/{SLUG}/sprites/{NUM}/clone", lambda s, m, q, b: reply(
        s.clone_sprite(m["slug"], int(m["num"]), b), 201)),
    ("POST", rf"/api/projects/{SLUG}/sprites/{NUM}/moving/export", lambda s, m, q, b: reply(
        s.export_sprite_moving(m["slug"], int(m["num"]), b))),
    ("POST", rf"/api/projects/{SLUG}/sprites/{NUM}/moving", lambda s, m, q, b: reply(
        s.import_sprite_moving(m["slug"], int(m["num"]), b))),
    ("GET", rf"/api/projects/{SLUG}/sprites/{NUM}/moving\.png", lambda s, m, q, b: image(
        s.sprite_moving_png(m["slug"], int(m["num"]), q.get("faction", "player"),
                            int(q["classId"]) if q.get("classId") else None))),
    ("POST", rf"/api/projects/{SLUG}/sprites", lambda s, m, q, b: reply(
        s.import_sprite(m["slug"], b), 201)),
    ("DELETE", rf"/api/projects/{SLUG}/sprites/{NUM}", lambda s, m, q, b: reply(
        s.delete_sprite(m["slug"], int(m["num"])))),
    ("POST", rf"/api/projects/{SLUG}/sprites/{NUM}/export", lambda s, m, q, b: reply(
        s.export_sprite_sheet(m["slug"], int(m["num"])))),
    ("POST", rf"/api/projects/{SLUG}/moving-sprites/{NUM}/export", lambda s, m, q, b: reply(
        s.export_moving_sprite_sheet(m["slug"], int(m["num"])))),
    ("GET", rf"/api/projects/{SLUG}/icons", lambda s, m, q, b: reply(s.list_icons(m["slug"]))),
    ("POST", rf"/api/projects/{SLUG}/icons", lambda s, m, q, b: reply(s.import_icon(m["slug"], b), 201)),
    ("GET", rf"/api/projects/{SLUG}/icons/{NUM}\.png", lambda s, m, q, b: image(
        s.icon_png(m["slug"], int(m["num"])))),
    ("POST", rf"/api/projects/{SLUG}/icons/{NUM}/export", lambda s, m, q, b: reply(
        s.export_icon(m["slug"], int(m["num"])))),
    ("POST", rf"/api/projects/{SLUG}/icons/{NUM}/clone", lambda s, m, q, b: reply(
        s.clone_icon(m["slug"], int(m["num"]), b), 201)),
    ("DELETE", rf"/api/projects/{SLUG}/icons/{NUM}", lambda s, m, q, b: reply(
        s.delete_icon(m["slug"], int(m["num"])))),
    ("GET", rf"/api/projects/{SLUG}/battle-anims", lambda s, m, q, b: reply(
        s.list_battle_anims(m["slug"]))),
    ("POST", rf"/api/projects/{SLUG}/battle-anims", lambda s, m, q, b: reply(
        s.new_battle_anim(m["slug"], b), 201)),
    ("POST", rf"/api/projects/{SLUG}/battle-anims/{NUM}/export", lambda s, m, q, b: reply(
        s.export_battle_anim(m["slug"], int(m["num"]), b))),
    ("GET", rf"/api/projects/{SLUG}/battle-anims/{NUM}/frames", lambda s, m, q, b: reply(
        s.battle_anim_frames(m["slug"], int(m["num"]), q.get("faction", "player"), int(q.get("mode", "0"))))),
    ("GET", rf"/api/projects/{SLUG}/battle-anims/{NUM}", lambda s, m, q, b: reply(
        s.get_battle_anim(m["slug"], int(m["num"])))),
    ("PUT", rf"/api/projects/{SLUG}/battle-anims/{NUM}", lambda s, m, q, b: reply(
        s.put_battle_anim(m["slug"], int(m["num"]), b))),
    ("DELETE", rf"/api/projects/{SLUG}/battle-anims/{NUM}", lambda s, m, q, b: reply(
        s.delete_battle_anim(m["slug"], int(m["num"])))),
    ("GET", rf"/api/projects/{SLUG}/effects", lambda s, m, q, b: reply(s.list_effects(m["slug"]))),
    ("POST", rf"/api/projects/{SLUG}/effects", lambda s, m, q, b: reply(s.new_effect(m["slug"], b), 201)),
    ("POST", rf"/api/projects/{SLUG}/effects/{EFFECT}/export", lambda s, m, q, b: reply(
        s.export_effect(m["slug"], m["effect"], b))),
    ("GET", rf"/api/projects/{SLUG}/effects/{EFFECT}/frames", lambda s, m, q, b: reply(
        s.effect_frames(m["slug"], m["effect"], q.get("sequence"), q.get("variant")))),
    ("GET", rf"/api/projects/{SLUG}/effects/{EFFECT}", lambda s, m, q, b: reply(
        s.get_effect(m["slug"], m["effect"]))),
    ("PUT", rf"/api/projects/{SLUG}/effects/{EFFECT}", lambda s, m, q, b: reply(
        s.put_effect(m["slug"], m["effect"], b))),
    ("DELETE", rf"/api/projects/{SLUG}/effects/{EFFECT}", lambda s, m, q, b: reply(
        s.delete_effect(m["slug"], m["effect"]))),
    ("GET", rf"/api/projects/{SLUG}/tile-anims", lambda s, m, q, b: reply(s.list_tile_anims(m["slug"]))),
    ("POST", rf"/api/projects/{SLUG}/tile-anims", lambda s, m, q, b: reply(s.new_tile_anim(m["slug"], b), 201)),
    ("POST", rf"/api/projects/{SLUG}/tile-anims/export", lambda s, m, q, b: reply(
        s.export_tile_anim(m["slug"], b))),
    ("GET", rf"/api/projects/{SLUG}/tile-anims/frames", lambda s, m, q, b: reply(s.tile_anim_frames(
        m["slug"], number(q, "tileset"), q.get("id"), number(q, "objAnimId"), number(q, "bank")))),
    ("GET", rf"/api/projects/{SLUG}/tile-anims/preview", lambda s, m, q, b: reply(s.tile_anim_preview(
        m["slug"], number(q, "tileset"), number(q, "chapter")))),
    ("PUT", rf"/api/projects/{SLUG}/tile-anims/{EFFECT}", lambda s, m, q, b: reply(
        s.put_tile_anim(m["slug"], m["effect"], b))),
    ("DELETE", rf"/api/projects/{SLUG}/tile-anims/{EFFECT}", lambda s, m, q, b: reply(
        s.delete_tile_anim(m["slug"], m["effect"]))),
    ("POST", rf"/api/projects/{SLUG}/assets/open", lambda s, m, q, b: reply(
        s.open_asset_file(m["slug"], b))),
    ("GET", rf"/api/projects/{SLUG}/sprites/map/{NUM}\.png", lambda s, m, q, b: image(
        s.sprite_png(m["slug"], int(m["num"]), q.get("faction", "player"),
                     int(q.get("frame", "0")), q.get("strip") == "1"))),
    ("GET", rf"/api/projects/{SLUG}/sprites/moving/{NUM}\.png", lambda s, m, q, b: image(
        s.moving_sprite_png(m["slug"], int(m["num"]), q.get("faction", "player")))),
    ("GET", rf"/api/projects/{SLUG}/terrains", lambda s, m, q, b: reply(s.get_terrains(m["slug"]))),
    ("PUT", rf"/api/projects/{SLUG}/terrains", lambda s, m, q, b: reply(s.put_terrains(m["slug"], b))),
    ("GET", rf"/api/projects/{SLUG}/terrain-names", lambda s, m, q, b: reply(s.terrain_names(m["slug"]))),
    ("GET", rf"/api/projects/{SLUG}/tileset-configs/{NUM}", lambda s, m, q, b: reply(
        s.get_tileset_config(m["slug"], int(m["num"])))),
    ("PUT", rf"/api/projects/{SLUG}/tileset-configs/{NUM}", lambda s, m, q, b: reply(
        s.put_tileset_config(m["slug"], int(m["num"]), b))),
    ("GET", rf"/api/projects/{SLUG}/tileset-palettes/{NUM}", lambda s, m, q, b: reply(
        s.get_tileset_palette(m["slug"], int(m["num"])))),
    ("PUT", rf"/api/projects/{SLUG}/tileset-palettes/{NUM}", lambda s, m, q, b: reply(
        s.put_tileset_palette(m["slug"], int(m["num"]), b))),
    ("GET", rf"/api/projects/{SLUG}/tilesets", lambda s, m, q, b: reply(s.tilesets(m["slug"]))),
    ("GET", rf"/api/projects/{SLUG}/tilesets/{NUM}\.png", lambda s, m, q, b: image(
        s.project_tileset_png(m["slug"], int(m["num"])))),
    ("GET", rf"/api/projects/{SLUG}/tilesets/{NUM}/graphics", lambda s, m, q, b: reply(
        s.get_tileset_graphics(m["slug"], int(m["num"])))),
    ("PUT", rf"/api/projects/{SLUG}/tilesets/{NUM}/graphics", lambda s, m, q, b: reply(
        s.put_tileset_graphics(m["slug"], int(m["num"]), b))),
    ("DELETE", rf"/api/projects/{SLUG}/tilesets/{NUM}/graphics", lambda s, m, q, b: reply(
        s.delete_tileset_graphics(m["slug"], int(m["num"])))),
    ("POST", rf"/api/projects/{SLUG}/tilesets/{NUM}/export", lambda s, m, q, b: reply(
        s.export_tileset_sheet(m["slug"], int(m["num"]), b))),
    ("POST", rf"/api/projects/{SLUG}/tilesets/{NUM}/clone", lambda s, m, q, b: reply(
        s.clone_tileset(m["slug"], int(m["num"]), b), 201)),
    ("GET", rf"/api/projects/{SLUG}/tilesets/{NUM}/brushes", lambda s, m, q, b: reply(
        s.brushes(m["slug"], int(m["num"])))),
    ("POST", rf"/api/projects/{SLUG}/build", lambda s, m, q, b: reply(s.build(
        m["slug"], rom_assets.base_rom_path(), q.get("chapter", fields(b).get("chapter")),
        playtest=(q.get("playtest") in ("1", "true") or bool(fields(b).get("playtest")))))),
    ("GET", rf"/api/projects/{SLUG}/rom/MyHack\.gba", lambda s, m, q, b: (
        200, ROM_TYPE, s.rom_bytes(m["slug"]))),
    ("POST", rf"/api/projects/{SLUG}/launch-native", lambda s, m, q, b: reply(s.launch_native(
        m["slug"], rom_assets.base_rom_path(), q.get("chapter", fields(b).get("chapter")),
        b.get("dryRun") is True))),
    ("GET", rf"/api/tilesets/{NUM}/brushes", lambda s, m, q, b: reply(
        rom_assets.autotile_brushes(int(m["num"])))),
    ("GET", r"/api/terrain", lambda s, m, q, b: reply(rom_assets.TERRAIN_NAMES)),
    ("GET", r"/api/backgrounds", lambda s, m, q, b: reply(rom_assets.backgrounds())),
    ("GET", rf"/api/backgrounds/{NUM}\.png", lambda s, m, q, b: image(
        rom_assets.background_png(int(m["num"])))),
    ("GET", r"/api/tilesets", lambda s, m, q, b: reply(rom_assets.tilesets())),
    ("GET", rf"/api/tilesets/{NUM}\.png", lambda s, m, q, b: image(
        s.project_tileset_png(q["project"], int(m["num"])) if "project" in q
        else rom_assets.tileset_png(int(m["num"])))),
    ("GET", rf"/api/sprites/map/{NUM}\.png", lambda s, m, q, b: image(
        rom_assets.map_sprite_png(int(m["num"]), q.get("faction", "player"),
                                  int(q.get("frame", "0")), q.get("strip") == "1"))),
    ("GET", rf"/api/sprites/moving/{NUM}\.png", lambda s, m, q, b: image(
        rom_assets.moving_map_sprite_strip_png(int(m["num"]), q.get("faction", "player")))),
    ("GET", rf"/api/sprites/battle/{NUM}/frames", lambda s, m, q, b: reply(
        rom_assets.battle_anim_frames(int(m["num"]), q.get("faction", "player"), int(q.get("mode", "0"))))),
    ("GET", rf"/api/sprites/battle/{NUM}\.png", lambda s, m, q, b: image(
        rom_assets.battle_anim_png(int(m["num"]), q.get("faction", "player"), int(q.get("mode", "8"))))),
    ("GET", rf"/api/portraits/{NUM}\.png", lambda s, m, q, b: image(
        rom_assets.portrait_png(int(m["num"]), q.get("mini") == "1"))),
    ("GET", rf"/api/icons/item/{NUM}\.png", lambda s, m, q, b: image(
        rom_assets.item_icon_png(int(m["num"])))),
    ("GET", rf"/api/icons/affinity/{NUM}\.png", lambda s, m, q, b: image(
        rom_assets.affinity_icon_png(int(m["num"])))),
]]


class Handler(BaseHTTPRequestHandler):
    server_version = "FEHackStudio"

    def dispatch(self):
        try:
            status, content_type, data = self.route()
        except projects.ProjectError as error:
            status, content_type, data = reply(
                {"error": str(error), **getattr(error, "details", {})}, error.status)
        except rom_assets.AssetNotFound as error:
            status, content_type, data = reply({"error": str(error)}, 404)
        except rom_assets.AssetError as error:
            status, content_type, data = reply({"error": str(error)}, 503)
        except Exception as error:  # keep the server answering; report the cause
            self.log_error("%r", error)
            status, content_type, data = reply({"error": f"server error: {error}"}, 500)
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        if content_type == ROM_TYPE:
            self.send_header("Content-Disposition", 'attachment; filename="MyHack.gba"')
        url = urlsplit(self.path)
        # Project images change as the project is edited; ROM images do not.
        project_scoped = url.path.startswith("/api/projects/") or "project" in parse_qs(url.query)
        cache = "max-age=3600" if content_type == "image/png" and not project_scoped else "no-store"
        self.send_header("Cache-Control", cache)
        self.end_headers()
        self.wfile.write(data)

    def route(self):
        # Local tool: refuse DNS-rebound hosts, and require a JSON content type on
        # writes so other web origins cannot send them without a CORS preflight.
        if urlsplit("//" + self.headers.get("Host", "")).hostname not in LOCAL_HOSTS:
            return reply({"error": "forbidden host"}, 403)
        url = urlsplit(self.path)
        query = {key: values[-1] for key, values in parse_qs(url.query).items()}
        body = None
        if self.command in ("POST", "PUT"):
            if self.headers.get_content_type() != "application/json":
                return reply({"error": "Content-Type must be application/json"}, 415)
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 <= length <= MAX_BODY:
                    return reply({"error": "request body too large"}, 413)
                body = json.loads(self.rfile.read(length) or b"{}")
            except ValueError:
                return reply({"error": "invalid JSON body"}, 400)
        for method, pattern, handler in ROUTES:
            match = pattern.fullmatch(url.path)
            if match and method == self.command:
                return handler(self.server.store, match, query, body)
        return reply({"error": f"no route for {self.command} {url.path}"}, 404)

    do_GET = do_POST = do_PUT = do_DELETE = dispatch

    def log_request(self, code="-", size="-"):
        pass


def make_server(port=PORT, projects_dir=None):
    server = ThreadingHTTPServer((HOST, port), Handler)
    server.store = projects.ProjectStore(projects_dir)
    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--projects", help="projects directory (default: <repo>/projects)")
    args = parser.parse_args()
    server = make_server(args.port, args.projects)
    print(f"FE8 Hack Studio API on http://{HOST}:{server.server_address[1]}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
