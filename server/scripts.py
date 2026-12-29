"""RPGScript files of a project (scripts/*.rpgscript), their lint and catalog.

Mixed into projects.ProjectStore.
"""
import rpgscript_fe8
import rom_assets
from storage import NotFound, ProjectError, check_id, read_json, require_object

MAX_SOURCE = 256 * 1024
ROUTE_NAMES = ("lint", "catalog")


def check_name(name):
    if not isinstance(name, str) or check_id(name) in ROUTE_NAMES:
        raise ProjectError(f"invalid script name {name!r}")
    return name


def check_source(source):
    if not isinstance(source, str) or len(source) > MAX_SOURCE:
        raise ProjectError("source must be text of at most 256 KiB")
    return source.replace("\r\n", "\n")


class ScriptMixin:
    def _script_path(self, slug, name):
        return self.path(slug) / "scripts" / f"{check_name(name)}.rpgscript"

    @staticmethod
    def _script_chapters(directory):
        """{script file stem: chapter id} for every campaign chapter."""
        result = {}
        for key in read_json(directory / "campaign.json").get("chapters", []):
            chapter = read_json(directory / "chapters" / f"{check_id(key)}.json", {})
            result[rpgscript_fe8.chapter_file(key, chapter)] = key
        return result

    def list_scripts(self, slug):
        with self.lock:
            directory = self.path(slug)
            chapters = self._script_chapters(directory)
            titles = {
                key: (read_json(directory / "chapters" / f"{check_id(key)}.json", {}).get("title") or key)
                for key in chapters.values()
            }
            files = rpgscript_fe8.script_files(directory)
            functions = []
            for p in files:
                parsed, _ = rpgscript_fe8.parse(rpgscript_fe8.read_script(p), p.name)
                for sc in parsed:
                    functions.append({"name": sc.name, "file": p.stem, "trigger": sc.trigger})
            return {"scripts": [{"name": p.stem, "chapter": chapters.get(p.stem)} for p in files],
                    "chapters": [{"id": key, "script": stem, "title": titles.get(key, key)} for stem, key in chapters.items()],
                    "functions": functions}

    def get_script(self, slug, name):
        with self.lock:
            path = self._script_path(slug, name)
            if not path.is_file():
                raise NotFound(f"no script {name!r}")
            return {"name": name, "source": rpgscript_fe8.read_script(path)}

    def put_script(self, slug, name, data):
        source = check_source(require_object(data).get("source"))
        with self.lock:
            path = self._script_path(slug, name)
            path.parent.mkdir(exist_ok=True)
            temp = path.with_suffix(".tmp")
            temp.write_text(source, encoding="utf-8", newline="\n")
            temp.replace(path)
            self._touch(self.path(slug))
            return {"name": name, "source": source}

    def delete_script(self, slug, name):
        with self.lock:
            path = self._script_path(slug, name)
            if not path.is_file():
                raise NotFound(f"no script {name!r}")
            path.unlink()
            self._touch(self.path(slug))
            return {"deleted": name}

    def _script_context(self, directory, name):
        """(context, helper Scripts of the other files) for the script file `name`."""
        chapter = self._script_chapters(directory).get(name)
        context = rpgscript_fe8.project_context(directory, rpgscript_fe8.vanilla_speakers(), chapter)
        library = []
        for path in rpgscript_fe8.script_files(directory):
            if path.stem != name:
                scripts, _ = rpgscript_fe8.parse(rpgscript_fe8.read_script(path), path.name)
                library += [s for s in scripts if not s.trigger]
        return context, library

    def lint_script(self, slug, data):
        source = check_source(require_object(data).get("source"))
        name = check_name(data.get("name"))
        rom_assets.load()  # report a missing base ROM as such
        with self.lock:
            context, library = self._script_context(self.path(slug), name)
        return rpgscript_fe8.lint(source, context, library, f"{name}.rpgscript")

    def script_catalog(self, slug, name=None):
        """Everything the editor can complete, for the script `name`."""
        rom_assets.load()
        with self.lock:
            directory = self.path(slug)
            context, library = self._script_context(directory, check_name(name) if name else "")
            own = read_json(directory / "units.json", {}).get("units", {})
        project = {key.lower() for key in own}
        return {
            "commands": [{"name": n, "params": list(p), "doc": d}
                         for n, (p, d) in rpgscript_fe8.COMMANDS.items()],
            "conditionals": [{"name": n, "doc": d} for n, d in rpgscript_fe8.CONDITIONALS.items()],
            "triggers": list(rpgscript_fe8.TRIGGERS),
            "emotes": list(rpgscript_fe8.EMOTES),
            "portraitSlots": list(rpgscript_fe8.PORTRAIT_SLOTS),
            "backgrounds": rom_assets.backgrounds(),
            "units": [{"name": n, "portrait": u.get("portrait"), "project": n in project}
                      for n, u in context.units.items()],
            "portraits": sorted(context.portraits),
            "waves": sorted(context.waves),
            "flags": sorted(context.flags),
            "globalFlags": sorted(context.global_flags),
            "chapters": list(context.chapters),
            "markers": [{"name": k, "x": xy[0], "y": xy[1]} for k, xy in sorted(context.markers.items())],
            "items": sorted(context.items),
            "helpers": sorted({s.name for s in library}),
        }
