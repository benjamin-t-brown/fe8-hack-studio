#!/usr/bin/env python3
"""RPGScript parser, linter and compiler tests: python tools/test_rpgscript.py

The ROM build tests need the clean FE8 US ROM (see FE8_US_ROM).
"""
import json
import os
import shutil
import struct
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.dont_write_bytecode = True
import build_rom  # noqa: E402
import rpgscript_fe8 as rs  # noqa: E402

BASE_ROM = os.environ.get("FE8_US_ROM") or build_rom.DEFAULT_BASE_ROM


def context(**changes):
    values = dict(units={"seth": {"character": 2, "portrait": 4}, "eirika": {"character": 1, "portrait": 2},
                         "franz": {"character": 4, "portrait": 5}, "raider": {"character": 128}},
                  waves={"player", "ambush"}, flags={"ambush": 8, "met": 9},
                  portraits={2, 4, 5}, map_size=(15, 12), chapters={"ch01": 0, "ch02": 1})
    values.update(changes)
    return rs.Context(**values)


def compile_one(source, **changes):
    scripts, errors = rs.parse(source)
    assert not errors, errors
    env = rs.PreviewEnv()
    compiler = rs.Compiler(context(**changes), {s.name: s for s in scripts}, env)
    words, _ = compiler.compile(scripts[0])
    return words, env.messages, compiler.diagnostics


def lint(source, **changes):
    return rs.lint(source, context(**changes))["diagnostics"]


END = 0x0120
MSG = rs.SCRIPT_MESSAGES.start


def talk(msg):
    return [0x1A20, 0x1B20 | msg << 16, 0x1D20, 0x1B22]


class ParserTest(unittest.TestCase):
    def test_headers_helpers_and_blocks(self):
        scripts, errors = rs.parse(
            "// comment\n#load@opening\n@this\n  +:greet()\n#area@gate(1,2,3,4,met)\n"
            "#action@lever(3,5)\n#turn@later(3, red)\n@greet\n  +?once(met):{\n"
            '    Seth: "Hi // not a comment" // comment\n  }\n  +?else:{\n    +waitMs(10)\n  }\n')
        self.assertEqual(errors, [])
        self.assertEqual([(s.trigger, s.name) for s in scripts],
                         [("load", "opening"), ("area", "gate"), ("action", "lever"),
                          ("turn", "later"), (None, "greet")])
        block = scripts[-1].body[0]
        self.assertEqual((block.kind, block.name, block.args), ("if", "once", ["met"]))
        self.assertEqual(block.body[0].text, "Hi // not a comment")
        self.assertEqual(block.orelse[0].name, "waitMs")

    def test_syntax_errors_have_positions(self):
        cases = {
            "@a\n  +waitMs(10\n": (2, 3, "syntax error"),
            '@a\n  Seth: "open\n': (2, 3, "unterminated"),
            "@a\n  }\n": (2, 3, "unmatched"),
            "@a\n  +?is(x):{\n": (2, 1, "never closed"),
            "@a\n  +?else:{\n  }\n": (2, 3, "must directly follow"),
            "@a\n  +?func(x):{\n  }\n": (2, 3, "cannot run on the GBA"),
            "  +waitMs(1)\n": (1, 3, "outside a script"),
            "#step@a\n": (1, 1, "trigger header"),
            "@a\n@a\n": (2, 1, "duplicate"),
            "#load@a\n#load@b\n": (2, 1, "one #load@"),
        }
        for source, (line, col, text) in cases.items():
            found = rs.parse(source)[1]
            self.assertTrue(found, source)
            self.assertEqual((found[0].line, found[0].col), (line, col), source)
            self.assertIn(text, found[0].message, source)


class DiagnosticsTest(unittest.TestCase):
    def assert_finding(self, statement, severity, text, **changes):
        found = lint(f"@a\n  {statement}\n", **changes)
        self.assertTrue(any(d["severity"] == severity and text in d["message"] and d["line"] == 2
                            for d in found), f"{statement}: {found}")

    def test_unknown_names(self):
        self.assert_finding("+explode()", "error", "unknown command")
        self.assert_finding("+loadUnits(nobody)", "error", "unknown wave")
        self.assert_finding("+moveUnit(nobody, 1, 1)", "error", "unknown unit")
        self.assert_finding('Nobody: "Hi"', "error", "unknown speaker")
        self.assert_finding('Raider: "Hi"', "error", "no portrait")
        self.assert_finding('Seth: "Hi"', "error", "unknown portrait", portraits={2})
        self.assert_finding('Seth&furious: "Hi"', "error", "unknown emote")
        self.assert_finding("+setFlag(nope)", "warning", "unknown flag")
        self.assert_finding("+:missing()", "error", "unknown script")
        self.assert_finding("+:a()", "error", "recursive")
        self.assert_finding("+nextChapter(ch09)", "error", "unknown chapter")
        self.assert_finding("+camera(99, 1)", "error", "x must be")
        self.assert_finding("+waitMs()", "error", "argument")
        self.assert_finding("+showPortrait(Seth, nowhere)", "error", "unknown portrait slot")
        self.assert_finding("+movePortrait(Seth, farRight)", "error", "not on screen")
        self.assert_finding("+removePortrait(midLeft)", "warning", "is empty")
        self.assert_finding("+removePortrait(Seth)", "warning", "not on screen")

    def test_gba_incompatible(self):
        self.assert_finding("+setTimeout(10)", "error", "not GBA compatible")
        self.assert_finding("+loadUnits([a, b])", "error", "not GBA compatible")
        self.assert_finding('Seth: "Hi {name}"', "error", "interpolation")
        self.assert_finding('Seth: "<color=RED>Hi</>"', "error", "markup")
        self.assert_finding('+?once(met): +:helper(1)', "error", "helper arguments")

    def test_line_width(self):
        self.assert_finding('Seth: "%s"' % ("word " * 10).strip(), "info", "characters")
        self.assert_finding(r'Seth: "a\nb\nc"', "warning", "split into pages")
        self.assertEqual(lint('@a\n  Seth: "%s"\n' % ("x" * rs.LINE_WIDTH)), [])

    def test_clean_script_and_stage(self):
        result = rs.lint('#load@opening\n@this\n  Seth&smile: "Hello."\n  Eirika: "Hi."\n', context())
        self.assertEqual(result["diagnostics"], [])
        self.assertEqual([(e["line"], e["speaker"], e["emote"], e["portrait"]) for e in result["stage"]],
                         [(3, "Seth", "smile", 4), (4, "Eirika", "normal", 2)])
        self.assertEqual(result["scripts"][0]["code"][-1]["words"], ["00000120"])


class CompilerTest(unittest.TestCase):
    def test_commands(self):
        words, _, found = compile_one(
            "@a\n  +loadUnits(ambush)\n  +moveUnit(Seth, 3, 4)\n  +camera(11, 6)\n  +camera(eirika)\n"
            "  +waitMs(500)\n  +fadeOut()\n  +fadeIn(4)\n  +playBgm(12)\n  +setFlag(met)\n"
            "  +setGlobalFlag(saved)\n  +nextChapter(ch02)\n")
        self.assertEqual(found, [])
        self.assertEqual(words, [
            0x2C40 | 1 << 16, 0, 0x3020,
            0x2F40, 2 | (3 | 4 << 8) << 16, 0x3020,
            0x2620 | (11 | 6 << 8) << 16, 0x2621 | 1 << 16,
            0x0E20 | 30 << 16, 0x1721 | 16 << 16, 0x1720 | 4 << 16, 0x1220 | 12 << 16,
            0x0229 | 9 << 16, 0x0229 | 0x65 << 16, 0x2A22 | 1 << 16, END])

    def test_dialogue_shares_one_message(self):
        words, messages, _ = compile_one(
            '@a\n  Seth: "One."\n  Eirika&closed: "Two."\n  Seth: "Three."\n  Franz: "Four."\n')
        self.assertEqual(words, [*talk(MSG), END])
        self.assertEqual(messages, [
            b"\x09\x10\x04\x01\x09One.\x03\x01"
            b"\x0c\x10\x02\x01\x0c\x80\x1dTwo.\x03\x01"
            b"\x09Three.\x03\x01"
            b"\x0c\x11\x0c\x10\x05\x01\x0cFour.\x03"])

    def test_portrait_commands_and_stage_cast(self):
        source = (
            "@a\n"
            "  +showPortrait(Seth, farLeft)\n"
            "  +showPortrait(Eirika, farRight)\n"
            '  Seth: "Ready."\n'
            "  +movePortrait(Seth, left)\n"
            '  Eirika: "Lead on."\n'
            "  +removePortrait(farRight)\n"
            '  Seth: "Alone now."\n'
            "  +clearPortraits()\n"
        )
        words, messages, found = compile_one(source)
        self.assertEqual(found, [])
        self.assertEqual(words, [*talk(MSG), END])
        self.assertEqual(messages, [
            b"\x08\x10\x04\x01\x08"          # showPortrait(Seth, farLeft)
            b"\x0d\x10\x02\x01\x0d"          # showPortrait(Eirika, farRight)
            b"\x08Ready.\x03\x01"            # Seth speaks in farLeft
            b"\x80\x0c"                      # movePortrait(Seth, left) (already active)
            b"\x0dLead on.\x03\x01"          # Eirika speaks in farRight
            b"\x0d\x11"                      # removePortrait(farRight)
            b"\x0aAlone now.\x03"            # Seth speaks in left (last say, no trailing NL)
            b"\x0a\x11"                      # clearPortraits()
        ])
        stage = rs.lint(source, context())["stage"]
        self.assertEqual([(e["line"], [(c["speaker"], c["slot"]) for c in e["cast"]]) for e in stage], [
            (2, [("Seth", "farLeft")]),
            (3, [("Seth", "farLeft"), ("Eirika", "farRight")]),
            (4, [("Seth", "farLeft"), ("Eirika", "farRight")]),
            (5, [("Seth", "left"), ("Eirika", "farRight")]),
            (6, [("Seth", "left"), ("Eirika", "farRight")]),
            (7, [("Seth", "left")]),
            (8, [("Seth", "left")]),
            (9, []),
        ])

    def test_once_is_and_else(self):
        words, _, found = compile_one(
            "@a\n  +?once(met):{\n    +waitMs(100)\n  }\n  +?is(ambush):{\n    +waitMs(100)\n  }\n"
            "  +?else:{\n    +waitMs(200)\n  }\n")
        self.assertEqual(found, [])
        self.assertEqual(words, [
            0x0321 | 9 << 16, 0x0C41 | 1 << 16, 0x0C, 0x0229 | 9 << 16, 0x0E20 | 6 << 16, 0x0820 | 1 << 16,
            0x0321 | 8 << 16, 0x0C40 | 3 << 16, 0x0C, 0x0E20 | 6 << 16, 0x0920 | 4 << 16,
            0x0820 | 3 << 16, 0x0E20 | 12 << 16, 0x0820 | 4 << 16, END])

    def test_choice(self):
        words, messages, found = compile_one(
            '@a\n  +showChoice(Seth, "Help them?", "Yes", helper, "No", flag:met)\n@helper\n  +waitMs(100)\n')
        self.assertEqual(found, [])
        self.assertEqual(messages, [b"\x09\x10\x04\x01\x09Help them?\x01\x18"])
        self.assertEqual(words, [
            *talk(MSG), 0x0540 | 7 << 16, 1, 0x0C41 | 2 << 16, 0x0C | 7 << 16,
            0x0E20 | 6 << 16, 0x0920 | 1 << 16, 0x0820 | 2 << 16,
            0x0229 | 9 << 16, 0x0820 | 1 << 16, END])
        _, messages, found = compile_one(
            '@a\n  +showChoice(Seth, "Which?", "Axe", none, "Bow", none, "Staff", none)\n')
        self.assertEqual(found, [])
        self.assertEqual([m.split(b"\x01")[-1] for m in messages], [b"Axe?\x18", b"Bow?\x18"])

    def test_catalog_is_current(self):
        self.assertEqual(rs.CATALOG_FILE.read_text(encoding="utf-8"), rs.catalog_source(),
                         "run: python tools/rpgscript_fe8.py --catalog")


SCENE = """#load@opening
@this
  +loadUnits(player)
  +?once(intro):{
    Seth&smile: "The road is quiet."
    Eirika: "Too quiet."
  }
  +:choose()
#area@ambush
@this
  +loadUnits(ambush)
  Eirika&wink: "An ambush!"
#area@camp(1,1,2,2)
@this
  +setGlobalFlag(camped)
#action@switch_note(3,5,note)
@this
  +showChoice("Pull it?", "Yes", flag:ambush, "No", none)
#turn@nudge(3)
@this
  Seth&half: "Hurry."
@victory
  Seth: "The road is clear."
  +nextChapter(title)
@choose
  +showChoice(Seth, "March on?", "Yes", none, "No", none)
"""


@unittest.skipUnless(Path(BASE_ROM).is_file(), "needs the clean FE8 US ROM")
class BuildTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.project = self.dir / "project"
        shutil.copytree(ROOT / "project", self.project)
        shutil.rmtree(self.project / "scripts", ignore_errors=True)
        (self.project / "scripts").mkdir()

    def build(self, source):
        (self.project / "scripts" / "ch01.rpgscript").write_text(source, encoding="utf-8")
        hooks, _ = build_rom.build(BASE_ROM, self.project, self.dir / "out")
        return hooks, (self.dir / "out" / "MyHack.gba").read_bytes()

    def words(self, rom, address):
        offset, result = address - build_rom.GBA, []
        while True:
            word = struct.unpack_from("<I", rom, offset)[0]
            result.append(word)
            offset += 4
            if word == END:
                return result

    def test_scripts_replace_and_add_events(self):
        hooks, rom = self.build(SCENE)
        chapter = hooks["chapters"]["ch01"]
        scripts = chapter["scripts"]
        self.assertEqual(set(scripts), {"opening", "ambush", "camp", "switch_note", "nudge", "victory"})
        opening = self.words(rom, scripts["opening"])
        self.assertEqual(opening[:3], [0x2C40 | 1 << 16, chapter["unit_groups"]["player"]["address"], 0x3020])
        self.assertEqual(opening[3] & 0xFFFF, 0x0321)  # ?once
        self.assertIn(chapter["unit_groups"]["ambush"]["address"], self.words(rom, scripts["ambush"]))
        # The victory guard stays in front of the scripted ending.
        self.assertEqual(self.words(rom, scripts["victory"])[0], 0x0321 | 8 << 16)
        self.assertEqual(self.words(rom, scripts["victory"])[-3:], [0x2A20, 0x0820, END])

        def event_list(name):
            offset = chapter["event_lists"][name] - build_rom.GBA
            result = []
            while struct.unpack_from("<I", rom, offset)[0] & 0xFFFF:
                result.append(struct.unpack_from("<III", rom, offset))
                offset += 12
            return result

        self.assertEqual([(e[0] & 0xFFFF, e[1], e[2]) for e in event_list("turn")],
                         [(2, scripts["nudge"], 3)])
        self.assertIn((11, scripts["camp"], 0x02020101), [(e[0] & 0xFFFF, e[1], e[2]) for e in event_list("misc")])
        self.assertIn(scripts["switch_note"], [e[1] for e in event_list("location")])
        messages = hooks["script_messages"]
        self.assertTrue(messages)
        sys.path.insert(0, str(ROOT / "server"))
        import rom_assets
        texts = [rom_assets.message(rom_assets.Rom(rom), m) for m in messages]
        self.assertTrue(any("The road is quiet." in t for t in texts), texts)
        self.assertTrue(any("Pull it?" in t for t in texts), texts)

    def test_build_is_deterministic_and_reports_errors(self):
        self.assertEqual(self.build(SCENE)[1], self.build(SCENE)[1])
        with self.assertRaisesRegex(build_rom.BuildError, r"ch01\.rpgscript:2:3: unknown wave"):
            self.build("#load@opening\n  +loadUnits(ghosts)\n")
        with self.assertRaisesRegex(build_rom.BuildError, r"ch01\.rpgscript:2:3: syntax error"):
            self.build("#load@opening\n  nonsense\n")

    def test_every_control_code_is_encodable(self):
        rom = build_rom.Rom(Path(BASE_ROM).read_bytes())
        codes = build_rom.huffman_codes(rom)
        lines = "".join(f'  Seth&{e}: "Hi."\n  Eirika: "Yo!"\n  Franz: "OK"\n' for e in rs.EMOTES)
        slots = "".join(f"  +showPortrait(Seth, {s})\n  +movePortrait(Seth, {s})\n" for s in rs.PORTRAIT_SLOTS)
        for message in compile_one("@a\n" + lines + slots + "  +clearPortraits()\n")[1]:
            build_rom.huffman_encode(codes, message + b"\0")

    def test_unencodable_text_is_a_diagnostic(self):
        with self.assertRaisesRegex(build_rom.BuildError, r":3:3: the game's text table cannot encode"):
            self.build('#load@opening\n  Seth: "Fine."\n  Seth: "Xavier"\n')

    def test_projects_without_scripts_are_unchanged(self):
        shutil.rmtree(self.project / "scripts")
        hooks, _ = build_rom.build(BASE_ROM, self.project, self.dir / "out")
        self.assertEqual((hooks["script_messages"], hooks["script_warnings"]), ([], []))


if __name__ == "__main__":
    unittest.main(verbosity=2)
