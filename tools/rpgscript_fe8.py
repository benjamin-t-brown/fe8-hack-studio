#!/usr/bin/env python3
"""The FE8 subset of RPGScript: parser, linter and event bytecode compiler.

    #load@opening              chapter start
    #area@ambush(7,5,7,9,flag) AREA trigger (rect, optional one-shot flag)
    #action@gate(3,5,flag)     Visit on a house/village tile
    #turn@reinforce(3,red)     start of turn (blue, red or green phase)
    @this                      optional, keeps rpgscript-vs linting the body
    @helper                    script without a trigger, run with +:helper()

A header without arguments only supplies the body of the chapter JSON script of
the same name. Linting and building run the same compiler; only the build also
checks the terrain under #action@ and the total dialogue budget. `python tools/rpgscript_fe8.py --catalog` regenerates
tools/fe8-scene-commands.ts.
"""
import json
import os
import re
import struct
import sys
from dataclasses import dataclass, field, replace
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CATALOG_FILE = ROOT / "tools" / "fe8-scene-commands.ts"

LINE_WIDTH, PAGE_LINES = 34, 2
TEMP_FLAGS = range(8, 40)
GLOBAL_FLAGS = range(0x65, 0x100)
# Vanilla story dialogue message ids that compiled scenes may take over.
SCRIPT_MESSAGES = range(0x910, 0xB00)

EV_END, EV_EVSET, EV_EVCHECK, EV_SVAL, EV_LABEL, EV_GOTO = 0x01, 0x02, 0x03, 0x05, 0x08, 0x09
EV_BRANCH, EV_STALL, EV_MUSIC, EV_FADE = 0x0C, 0x0E, 0x12, 0x17
EV_SETTEXTTYPE, EV_DISPLAYTEXT, EV_ENDTEXT = 0x1A, 0x1B, 0x1D
EV_LOMA, EV_CAMERA, EV_CHANGECHAPTER, EV_LOADUNIT, EV_MOVEUNIT, EV_ENUN = 0x25, 0x26, 0x2A, 0x2C, 0x2F, 0x30
EV_CHANGESTATE, EV_GIVEITEM = 0x34, 0x37
EV_SVAL, EV_CALL, EV_ASMC = 0x05, 0x0A, 0x0D
EVENT_SET_BG, EVENT_CLEAR_BG = 0x089EE2E8, 0x089EE2C4

TEXT_NL, TEXT_A, TEXT_LOADFACE, TEXT_CLEARFACE, TEXT_YES = 0x01, 0x03, 0x10, 0x11, 0x18
# FE8 inline dialogue pause bytes: (60fps frames, control byte).
TEXT_PAUSES = ((64, 0x07), (32, 0x06), (16, 0x05), (8, 0x04))
# FE8 portrait slots in left-to-right stage order, plus off-screen slide-in/out slots.
# name -> (open control byte, move control bytes)
PORTRAIT_SLOTS = {
    "farLeft": (0x08, b"\x80\x0a"),
    "midLeft": (0x09, b"\x80\x0b"),
    "left": (0x0A, b"\x80\x0c"),
    "right": (0x0B, b"\x80\x0d"),
    "midRight": (0x0C, b"\x80\x0e"),
    "farRight": (0x0D, b"\x80\x0f"),
    "farFarLeft": (0x0E, b"\x80\x10"),
    "farFarRight": (0x0F, b"\x80\x11"),
}
SLOT_ALIASES = {name.lower(): name for name in PORTRAIT_SLOTS}
AUTO_SLOTS = ("midLeft", "midRight")
FACE_SLOTS = (PORTRAIT_SLOTS["midLeft"][0], PORTRAIT_SLOTS["midRight"][0])
PORTRAIT_COMMANDS = {"showPortrait", "movePortrait", "removePortrait", "clearPortraits"}
EMOTES = {
    "normal": b"", "smile": b"\x17", "closed": b"\x80\x1d",
    "half": b"\x80\x1e", "wink": b"\x80\x1f",
}

# name -> (parameters, documentation). "?" marks an optional parameter.
COMMANDS = {
    "loadUnits": (("wave",), "Spawn a unit group (`player` or a wave) and wait for it to arrive."),
    "moveUnit": (("unit", "xOrMarker", "yOrSpeed?", "speed?"), "Walk a unit to `(x, y)` or a named map marker (optional speed 0-255, 0 = default) and wait."),
    "moveUnitAsync": (("unit", "xOrMarker", "yOrSpeed?", "speed?"), "Start walking a unit to `(x, y)` or a named map marker without waiting; call `+waitUnits()` when ready."),
    "waitUnits": ((), "Wait for all currently moving units (`ENUN`) to finish."),
    "removeUnit": (("unit",), "Remove a unit from the map (`DISA`)."),
    "hideUnit": (("unit",), "Hide a unit from the map while keeping its data (`REMU`)."),
    "showUnit": (("unit",), "Reveal a previously hidden unit (`REVEAL`)."),
    "giveGold": (("amount", "unit?"), "Add gold to party funds with the FE8 popup."),
    "takeGold": (("amount", "unit?"), "Subtract gold from party funds (clamped at 0)."),
    "giveItem": (("unit", "item"), "Give an item (by name in `items.json` or numeric id 1-254) with the FE8 popup."),
    "takeItem": (("unit", "item"), "Remove the first matching item from a unit's inventory."),
    "camera": (("xOrUnitOrMarker", "y?"), "Pan the camera to a tile `(x, y)`, a unit, or a named map marker."),
    "waitMs": (("ms",), "Pause, in milliseconds (converted to 60 fps frames)."),
    "fadeIn": (("speed?",), "Fade in from black (speed 1-64, default 16)."),
    "fadeOut": (("speed?",), "Fade out to black (speed 1-64, default 16)."),
    "setBackground": (("bg",), "Show an FE8 conversation background (by name like `castle_hall` or id 0-53)."),
    "clearBackground": ((), "Clear the conversation background and return to the map."),
    "playBgm": (("song",), "Start a song by FE8 song id."),
    "showPortrait": (("unit", "slot?"),
                     "Show a unit's portrait in a slot (`farLeft`, `midLeft`, `left`, `right`, "
                     "`midRight`, `farRight`, `farFarLeft`, `farFarRight`)."),
    "movePortrait": (("unit", "slot"),
                     "Slide an on-screen unit's portrait to another slot."),
    "removePortrait": (("unitOrSlot",),
                       "Remove a portrait from the scene by unit name or slot name."),
    "clearPortraits": ((), "Remove all portraits currently on screen."),
    "setFlag": (("flag",), "Set a chapter flag."),
    "setGlobalFlag": (("flag",), "Set a permanent flag that carries across chapters."),
    "showChoice": (("speaker?", "prompt", "label1", "target1", "label2", "target2",
                    "label3?", "target3?", "label4?", "target4?"),
                   'Ask 2-4 options, each `"Label", target`. A target is a helper script, '
                   "`flag:name`, `global:name` or `none`. More than two options are asked one "
                   "at a time; cancelling or skipping picks the last."),
    "nextChapter": (("chapter", "noSave?"),
                    "End the chapter and go to a campaign chapter (or `title`)."),
    "loadMap": (("chapterOrX?", "xOrY?", "y?"),
                "Swap the displayed map mid-cutscene (FE8 `LOMA`). Use `+loadMap()`, `+loadMap(x, y)` to reload this chapter's map, or `+loadMap(chapter, x?, y?)` for another chapter or ROM slot."),
}
CONDITIONALS = {
    "once": "`+?once(flag):{...}` runs the block only while the flag is unset, then sets it.",
    "is": "`+?is(flag):{...}` runs the block if the flag is set.",
    "isnot": "`+?isnot(flag):{...}` runs the block if the flag is not set.",
    "else": "`+?else:{...}` runs when the preceding condition was false.",
}
TRIGGERS = {"load": (0, 0), "area": (4, 5), "action": (2, 3), "turn": (1, 2)}  # argument counts
FACTIONS = {"blue": 0x00, "green": 0x40, "red": 0x80}
BACKGROUND_NAMES = (
    "house", "house_dark", "village", "village_sunset", "village_night",
    "town", "town_sunset", "town_night", "harbor", "ship_deck",
    "castle_gate", "castle_gate_night", "castle_courtyard", "castle_hall",
    "castle_hall_sunset", "castle_hall_night", "castle_corridor", "castle_corridor_night",
    "castle_room", "castle_room_night", "throne_room", "throne_room_night",
    "prison_cell", "dungeon", "plains", "plains_sunset", "plains_night",
    "plains_fog", "forest", "forest_dense", "forest_sunset", "forest_night",
    "mountain_pass", "desert", "desert_night", "volcano", "ruins",
    "ruins_night", "temple_exterior", "temple_interior", "temple_altar", "shrine",
    "tower_exterior", "tower_interior", "fortress_interior", "fortress_gate", "bridge",
    "riverside", "tavern", "shop", "camp", "camp_night", "darkness", "black",
)
BACKGROUND_IDS = {name: i for i, name in enumerate(BACKGROUND_NAMES)}
INCOMPATIBLE = re.compile(r"^(set|start|clear)(Timeout|Interval|Timer)|^(push|pop|splice|array|random)", re.I)


@dataclass
class Diagnostic:
    line: int
    col: int
    end_col: int
    severity: str
    message: str
    file: str = ""

    def json(self):
        return {"line": self.line, "col": self.col, "endCol": self.end_col,
                "severity": self.severity, "message": self.message}

    def __str__(self):
        return f"{self.file}:{self.line}:{self.col}: {self.message}"


@dataclass
class Node:
    kind: str  # say, command, call, if
    line: int
    col: int
    end_col: int
    name: str = ""
    args: list = field(default_factory=list)
    text: str = ""
    emote: str = ""
    body: list = field(default_factory=list)
    orelse: list = None


@dataclass
class Script:
    name: str
    line: int
    trigger: str = None  # load, area, action, turn or None for a helper
    args: list = field(default_factory=list)
    body: list = field(default_factory=list)
    end_col: int = 1
    file: str = ""


def strip_comment(line):
    quote = ""
    for i, c in enumerate(line):
        if quote:
            if c == quote and line[i - 1] != "\\":
                quote = ""
        elif c == '"':
            quote = c
        elif line.startswith("//", i):
            return line[:i]
    return line


def split_args(text):
    """Split at commas outside quotes and brackets."""
    parts, depth, quote, current = [], 0, "", ""
    for c in text:
        if quote:
            if c == quote:
                quote = ""
        elif c == '"':
            quote = c
        elif c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        elif c == "," and depth == 0:
            parts.append(current.strip())
            current = ""
            continue
        current += c
    if current.strip() or parts:
        parts.append(current.strip())
    return parts


def unquote(value):
    return value[1:-1] if len(value) > 1 and value[0] == value[-1] and value[0] in "\"'" else value


HEADER = re.compile(r"^#(\w+)@([\w-]*)\s*(?:\((.*)\))?$")
HELPER = re.compile(r"^@([\w-]+)$")
CONDITION = re.compile(r"^\+?\?(\w+)\s*(?:\(([^()]*)\))?\s*:\s*(.*)$")
CALL = re.compile(r"^\+:([\w-]+)\s*\((.*)\)\s*;?$")
COMMAND = re.compile(r"^\+(\w+)\s*\((.*)\)\s*;?$")
DIALOGUE = re.compile(r'^\+?([^:"&+?#@$>(){}]+?)\s*(?:&\s*(\w*))?\s*:\s*"(.*)"$')


def parse(source, filename=""):
    """Returns ([Script], [Diagnostic])."""
    scripts, diagnostics, names = [], [], set()
    current = None
    stack = []  # open blocks: (statement list, opening if node)
    last_if = None  # the ?if that a following ?else belongs to

    for number, raw in enumerate(source.split("\n"), start=1):
        line = strip_comment(raw).strip()
        if not line:
            continue
        col = len(raw) - len(raw.lstrip()) + 1
        end = col + len(line)

        def report(message, severity="error"):
            diagnostics.append(Diagnostic(number, col, end, severity, message, filename))

        def begin(name, trigger, args):
            script = Script(name, number, trigger, args, end_col=end, file=filename)
            key = "opening" if trigger == "load" else name
            if key in names:
                report(f"duplicate script name {key!r}" + (" (a file has one #load@)" if trigger == "load" else ""))
            names.add(key)
            scripts.append(script)
            return script

        if line.startswith("#") or (line.startswith("@") and line != "@this"):
            if stack:
                report("missing '}' before this script")
                stack.clear()
            last_if = None
            if line.startswith("@"):
                match = HELPER.match(line)
                if not match:
                    report("a script header is '@name'")
                    current = None
                else:
                    current = begin(match[1], None, [])
                continue
            match = HEADER.match(line)
            if not match or match[1] not in TRIGGERS:
                report("a trigger header is #load@name, #area@name(x1,y1,x2,y2), "
                       "#action@name(x,y) or #turn@name(turn)")
                current = Script("", number)
                continue
            trigger, name, args = match[1], match[2], split_args(match[3] or "")
            if not name:
                name = "opening" if trigger == "load" else ""
                if not name:
                    report(f"#{trigger}@ needs a script name")
                    name = f"{trigger}_{number}"
            low, high = TRIGGERS[trigger]
            if args and not low <= len(args) <= high:
                report(f"#{trigger}@ takes {low} to {high} arguments")
                args = []
            current = begin(name, trigger, args)
            continue
        if line == "@this":
            if current is None:
                report("@this must follow a trigger header")
            continue
        if current is None:
            report("statement outside a script (start with #load@name or @name)")
            continue

        block = stack[-1][0] if stack else current.body
        if line == "}":
            if not stack:
                report("unmatched '}'")
            else:
                last_if = stack.pop()[1]
            continue

        node = None
        condition = CONDITION.match(line)
        if condition:
            kind, argument, rest = condition[1], unquote((condition[2] or "").strip()), condition[3].strip()
            if kind == "else":
                if last_if is None or last_if.orelse is not None:
                    report("+?else must directly follow a ?once, ?is or ?isnot block")
                    owner = Node("if", number, col, end, "is", ["?"])
                else:
                    owner = last_if
                owner.orelse = []
                target = owner.orelse
                opened = Node("if", number, col, end, "else")
            elif kind in CONDITIONALS:
                if not re.fullmatch(r"[\w-]+", argument):
                    report(f"?{kind} needs one flag name")
                owner = Node("if", number, col, end, kind, [argument])
                block.append(owner)
                target, opened = owner.body, owner
            else:
                report(f"?{kind} cannot run on the GBA (use ?once, ?is, ?isnot or ?else)")
                owner = Node("if", number, col, end, "is", ["?"])
                target, opened = owner.body, owner
            if rest == "{":
                stack.append((target, opened if opened.name != "else" else None))
                last_if = None
                continue
            last_if = opened if opened.name != "else" else None
            if not rest:
                report("expected '{' or a statement after ':'")
                continue
            block, line = target, rest
        else:
            last_if = None

        if match := DIALOGUE.match(line):
            node = Node("say", number, col, end, match[1].strip(), text=match[3],
                        emote=match[2] if match[2] is not None else "")
        elif match := CALL.match(line):
            node = Node("call", number, col, end, match[1], split_args(match[2]))
        elif match := COMMAND.match(line):
            node = Node("command", number, col, end, match[1], split_args(match[2]))
        elif line.startswith("$"):
            report('use +showChoice("Prompt", "Label", target, ...) for choices')
        elif line.count('"') % 2:
            report("unterminated string")
        elif line.startswith("?"):
            report("invalid conditional, did you forget '+'?")
        else:
            report('syntax error: expected +command(...), +:helper() or Speaker: "Text"')
        if node:
            block.append(node)

    if stack:
        line = stack[-1][1].line if stack[-1][1] else len(source.split("\n"))
        diagnostics.append(Diagnostic(line, 1, 2, "error", "block is never closed with '}'", filename))
    return scripts, diagnostics


def command(cmd, sub=0, arg=0, words=()):
    length = 2 + 2 * len(words)
    return [(cmd << 8 | length << 4 | sub) | (arg & 0xFFFF) << 16, *words]


def wrap(line, width):
    out = [""]
    for word in line.split(" "):
        while len(word) > width:
            out, word = out + [word[:width]], word[width:]
        joined = f"{out[-1]} {word}" if out[-1] else word
        if len(joined) <= width:
            out[-1] = joined
        else:
            out.append(word)
    return [part for part in out if part]


@dataclass
class Context:
    """What names a script may refer to. Keys of `units` and `speakers` are lower case."""
    units: dict = field(default_factory=dict)      # {name: {character, portrait?}}
    waves: set = field(default_factory=set)
    flags: dict = field(default_factory=dict)      # chapter flag name -> 8..39
    global_flags: dict = field(default_factory=dict)  # shared and extended across chapters
    portraits: set = None                          # valid portrait ids, None = unchecked
    map_size: tuple = None
    chapters: dict = field(default_factory=dict)   # id -> ROM slot or None
    items: dict = field(default_factory=dict)      # lower-case item name -> item id
    markers: dict = field(default_factory=dict)    # lower-case marker name -> (x, y)
    current_chapter: str = None                    # active chapter id when compiling/linting a chapter script
    encodable: object = None                       # bytes -> bool, the game's text tree
    unencodable_detail: object = None              # bytes -> str | None, offending snippet


class Compiler:
    """Compiles scripts of one chapter.

    `env` provides unit_group(name) -> address and message(raw bytes) -> id.
    """

    def __init__(self, context, helpers, env=None):
        self.context, self.helpers = context, helpers
        self.env = env or PreviewEnv()
        self.flags = dict(context.flags)
        self.diagnostics = []
        self.stage = []  # one entry per dialogue line, for the editor preview
        self.external = set()  # helper names from other files (preview only)
        self.file = ""
        self.in_bg = False

    def report(self, node, message, severity="error"):
        entry = Diagnostic(node.line, node.col, node.end_col, severity, message, self.file)
        if entry not in self.diagnostics:
            self.diagnostics.append(entry)

    # ----- names -----

    def flag(self, node, name, permanent=False, quiet=False):
        if not permanent and name in self.flags:
            return self.flags[name]
        if name in self.context.global_flags:
            return self.context.global_flags[name]
        if not re.fullmatch(r"[\w-]+", name):
            self.report(node, f"bad flag name {name!r}")
            return 0
        table, ids = ((self.context.global_flags, GLOBAL_FLAGS) if permanent
                      else (self.flags, TEMP_FLAGS))
        free = next((i for i in ids if i not in table.values()), None)
        if free is None:
            self.report(node, f"no free {'global' if permanent else 'chapter'} flag for {name!r}")
            return 0
        if not permanent and not quiet:
            self.report(node, f"unknown flag {name!r}: using free chapter flag {free}", "warning")
        table[name] = free
        return free

    def unit(self, node, name):
        unit = self.context.units.get(unquote(name).lower())
        if unit is None:
            self.report(node, f"unknown unit {unquote(name)!r}")
        return unit

    def face(self, node, name):
        unit = self.context.units.get(name.lower())
        if unit is None:
            self.report(node, f"unknown speaker {name!r}")
            return 0
        portrait = unit.get("portrait")
        if portrait is None:
            self.report(node, f"speaker {name!r} has no portrait")
            return 0
        if not 0 < portrait < 512 or (portrait & 0xFF) == 0 or (
                self.context.portraits is not None and portrait not in self.context.portraits):
            self.report(node, f"unknown portrait {portrait} for speaker {name!r}")
            return 0
        return portrait

    def number(self, node, value, low, high, label):
        if not re.fullmatch(r"-?(0x[0-9a-fA-F]+|\d+)", value) or not low <= int(value, 0) <= high:
            self.report(node, f"{label} must be a number {low}..{high}, got {value!r}")
            return low
        return int(value, 0)

    def item_id(self, node, raw):
        text = unquote(raw)
        if re.fullmatch(r"0x[0-9a-fA-F]+|\d+", text):
            return self.number(node, text, 1, 254, "item id")
        item = self.context.items.get(text.lower())
        if item is None:
            self.report(node, f"unknown item {text!r} (define in items.json or pass an item id 1-254)")
            return 1
        return item

    def marker_pos(self, raw):
        return self.context.markers.get(unquote(raw).lower())

    def tile(self, node, x, y):
        width, height = self.context.map_size or (64, 64)
        return (self.number(node, x, 0, width - 1, "x"), self.number(node, y, 0, height - 1, "y"))

    def slot_name(self, node, value):
        name = SLOT_ALIASES.get(unquote(value).lower())
        if name is None:
            self.report(node, f"unknown portrait slot {unquote(value)!r} "
                              f"(use {', '.join(PORTRAIT_SLOTS)})")
        return name

    # ----- text -----

    def pages(self, node, text, limit=PAGE_LINES):
        """Validate dialogue and lay it out as pages of at most PAGE_LINES lines."""
        if re.search(r"</?[a-zA-Z=]*[^<>]*>", text):
            self.report(node, "markup tags are not supported by the GBA text engine")
        if re.search(r"\{[^}]*\}|\$\{", text):
            self.report(node, "string interpolation is not GBA compatible")
        text = text.replace('\\"', '"')
        if any(not " " <= c <= "~" for c in text):
            self.report(node, "text must be printable ASCII")
            text = "".join(c if " " <= c <= "~" else "?" for c in text)
        lines = []
        wrapped_len = 0
        for part in text.split("\\n"):
            if len(part) > LINE_WIDTH:
                wrapped_len = max(wrapped_len, len(part))
            lines += wrap(part, LINE_WIDTH)
        if not lines:
            self.report(node, "empty dialogue")
            lines = ["..."]
        if len(lines) > limit:
            self.report(node, f"{len(lines)} lines do not fit one box of {PAGE_LINES}: "
                              "it will be split into pages", "warning")
        elif wrapped_len:
            self.report(node, f"line is {wrapped_len} characters, wraps to {len(lines)} lines in one bubble", "info")
        return ["\n".join(lines[i:i + PAGE_LINES]) for i in range(0, len(lines), PAGE_LINES)]

    def conversation(self, nodes):
        """One message for consecutive dialogue lines and portrait commands."""
        raw, slots, active = bytearray(), {}, None
        recent = list(reversed(AUTO_SLOTS))  # least recently used auto-slot first
        summary = []

        def open_code(slot):
            return PORTRAIT_SLOTS[slot][0]

        def move_code(slot):
            return PORTRAIT_SLOTS[slot][1]

        def find_face(face):
            return next((s for s, info in slots.items() if info["face"] == face), None)

        def touch(slot):
            if slot in recent:
                recent.remove(slot)
                recent.append(slot)

        def clear_slot(slot):
            nonlocal active
            if slot in slots:
                raw.append(open_code(slot))
                raw.append(TEXT_CLEARFACE)
                del slots[slot]
                active = slot

        def load_into(slot, face, speaker):
            nonlocal active
            raw.append(open_code(slot))
            if slot in slots:
                raw.extend([TEXT_CLEARFACE, open_code(slot)])
            raw.extend([TEXT_LOADFACE, face & 0xFF, (face >> 8) + 1, open_code(slot)])
            slots[slot] = {"face": face, "speaker": speaker}
            active = slot
            touch(slot)

        def move_to(old_slot, new_slot):
            nonlocal active
            info = slots[old_slot]
            if old_slot == new_slot:
                if active != new_slot:
                    raw.append(open_code(new_slot))
                    active = new_slot
                touch(new_slot)
                return
            if new_slot in slots:
                clear_slot(new_slot)
            if active != old_slot:
                raw.append(open_code(old_slot))
            raw.extend(move_code(new_slot))
            del slots[old_slot]
            slots[new_slot] = info
            active = new_slot
            touch(new_slot)

        def cast_snapshot():
            return [{"slot": s, "speaker": slots[s]["speaker"], "portrait": slots[s]["face"] or None}
                    for s in PORTRAIT_SLOTS if s in slots]

        for idx, node in enumerate(nodes):
            if node.kind == "command":
                params = COMMANDS[node.name][0]
                required = sum(not p.endswith("?") for p in params)
                if not required <= len(node.args) <= len(params):
                    self.report(node, f"+{node.name}({', '.join(params)}) got {len(node.args)} argument(s)")
                    continue
                if any(a.startswith(("[", "{")) for a in node.args):
                    self.report(node, "arrays and objects are not GBA compatible")
                    continue
                if node.name == "waitMs":
                    ms = self.number(node, node.args[0], 0, 60000, "ms")
                    frames = max(8, round(ms * 60 / 1000))
                    rem = frames
                    for step_frames, code in TEXT_PAUSES:
                        while rem >= step_frames:
                            raw.append(code)
                            rem -= step_frames
                    if rem >= 4:
                        raw.append(0x04)
                    self.stage.append({"line": node.line, "speaker": None, "emote": "normal",
                                       "portrait": None, "pages": [], "cast": cast_snapshot(),
                                       "action": f"+waitMs({ms})",
                                       "event": {"kind": "wait", "ms": ms, "inline": True}})
                    summary.append(f"wait {ms}ms")
                    continue
                next_is_portrait = (idx + 1 < len(nodes) and nodes[idx + 1].kind == "command"
                                    and nodes[idx + 1].name in PORTRAIT_COMMANDS)
                if node.name == "showPortrait":
                    unit_name = unquote(node.args[0])
                    face = self.face(node, unit_name)
                    target = self.slot_name(node, node.args[1]) if len(node.args) > 1 else None
                    if face:
                        existing = find_face(face)
                        if target is None and len(node.args) == 1:
                            target = existing or next(
                                (s for s in AUTO_SLOTS if s not in slots),
                                next((s for s in PORTRAIT_SLOTS if s not in slots and not s.startswith("farFar")),
                                     recent[0]),
                            )
                        if target:
                            if existing == target:
                                slots[target]["speaker"] = unit_name
                                if active != target:
                                    raw.append(open_code(target))
                                    active = target
                                touch(target)
                            elif existing:
                                slots[existing]["speaker"] = unit_name
                                move_to(existing, target)
                            else:
                                load_into(target, face, unit_name)
                    label = f"+showPortrait({unit_name}{f', {target}' if target else ''})"
                    ev = {"kind": "showPortrait", "unit": unit_name, "slot": target}
                    if next_is_portrait:
                        ev["immediate"] = True
                    self.stage.append({"line": node.line, "speaker": None, "emote": "normal",
                                       "portrait": None, "pages": [], "cast": cast_snapshot(), "action": label,
                                       "event": ev})
                    summary.append(f"show {unit_name}")
                elif node.name == "movePortrait":
                    unit_name = unquote(node.args[0])
                    face = self.face(node, unit_name)
                    target = self.slot_name(node, node.args[1])
                    if face and target:
                        existing = find_face(face)
                        if existing is None:
                            self.report(node, f"{unit_name!r} is not on screen (use +showPortrait first)")
                        else:
                            slots[existing]["speaker"] = unit_name
                            move_to(existing, target)
                    label = f"+movePortrait({unit_name}, {target or unquote(node.args[1])})"
                    ev = {"kind": "movePortrait", "unit": unit_name, "slot": target}
                    if next_is_portrait:
                        ev["immediate"] = True
                    self.stage.append({"line": node.line, "speaker": None, "emote": "normal",
                                       "portrait": None, "pages": [], "cast": cast_snapshot(), "action": label,
                                       "event": ev})
                    summary.append(f"move {unit_name}")
                elif node.name == "removePortrait":
                    arg = unquote(node.args[0])
                    slot = SLOT_ALIASES.get(arg.lower())
                    if slot:
                        if slot in slots:
                            clear_slot(slot)
                        else:
                            self.report(node, f"portrait slot {slot!r} is empty", "warning")
                    else:
                        face = self.face(node, arg)
                        if face:
                            existing = find_face(face)
                            if existing:
                                clear_slot(existing)
                            else:
                                self.report(node, f"{arg!r} is not on screen", "warning")
                    ev = {"kind": "removePortrait", "target": slot or arg}
                    if next_is_portrait:
                        ev["immediate"] = True
                    self.stage.append({"line": node.line, "speaker": None, "emote": "normal",
                                       "portrait": None, "pages": [], "cast": cast_snapshot(),
                                       "action": f"+removePortrait({slot or arg})",
                                       "event": ev})
                    summary.append(f"remove {slot or arg}")
                elif node.name == "clearPortraits":
                    for s in [s for s in PORTRAIT_SLOTS if s in slots]:
                        clear_slot(s)
                    ev = {"kind": "clearPortraits"}
                    if next_is_portrait:
                        ev["immediate"] = True
                    self.stage.append({"line": node.line, "speaker": None, "emote": "normal",
                                       "portrait": None, "pages": [], "cast": cast_snapshot(),
                                       "action": "+clearPortraits()", "event": ev})
                    summary.append("clear portraits")
                continue

            face = self.face(node, node.name)
            emote = node.emote.lower() or "normal"
            if emote not in EMOTES:
                self.report(node, f"unknown emote {node.emote!r} (use {', '.join(EMOTES)})")
                emote = "normal"
            pages = self.pages(node, node.text)
            existing = find_face(face) if face else None
            if existing:
                slot = existing
                slots[slot]["speaker"] = node.name
                if active != slot:
                    raw.append(open_code(slot))
                active = slot
                touch(slot)
            else:
                slot = next((s for s in AUTO_SLOTS if s not in slots), recent[0])
                load_into(slot, face, node.name)
            self.stage.append({"line": node.line, "speaker": node.name, "emote": emote,
                               "portrait": face or None, "pages": pages, "cast": cast_snapshot()})
            smile = emote == "smile"
            raw += EMOTES[emote]
            encoded = [page.replace("\n", "\x01").encode("ascii") for page in pages]
            raw += b"\x03\x01".join(encoded)
            raw.append(TEXT_A)
            if smile:
                raw += EMOTES[emote]  # it is a toggle
            if any(n.kind == "say" for n in nodes[idx + 1:]):
                raw.append(TEXT_NL)
            summary.append(f"{node.name}: {pages[0].splitlines()[0]}")
        return bytes(raw), " / ".join(summary)

    def line_encodes(self, text):
        if not self.context.encodable:
            return True
        return all(self.context.encodable(part.encode("ascii", "replace"))
                   for part in wrap(text.replace("\\n", " "), LINE_WIDTH))

    # ----- code -----

    def emit(self, name, words):
        self.listing.append((len(self.code), name, words))
        self.code += words

    def label(self):
        self.labels += 1
        return self.labels

    def show_text(self, node, raw, summary):
        if self.context.encodable and not self.context.encodable(raw):
            bad = self.context.unencodable_detail(raw) if self.context.unencodable_detail else None
            what = f' "{bad}"' if bad else " this text"
            self.report(node, f"the game's text table cannot encode{what} (some rare capitals "
                              "or symbols only exist next to certain letters): reword it")
            return
        msg = self.env.message(raw)
        if not self.in_bg:
            self.emit("TEXTSTART", command(EV_SETTEXTTYPE))
        self.emit(f"TEXTSHOW {msg:#05x}  ; {summary[:60]}", command(EV_DISPLAYTEXT, 0, msg))
        self.emit("TEXTEND", command(EV_ENDTEXT))
        if not self.in_bg:
            self.emit("REMA", command(EV_DISPLAYTEXT, 2))

    @staticmethod
    def _is_dialogue(node):
        return node.kind == "say" or (node.kind == "command" and node.name in PORTRAIT_COMMANDS)

    def _expand_calls(self, nodes, calls):
        """Inline helper calls before grouping dialogue runs so helpers share the stage."""
        expanded = []
        for node in nodes:
            if node.kind == "call":
                if node.args:
                    self.report(node, "helper arguments need dynamic values, which FE8 events lack")
                helper = self.helpers.get(node.name)
                if helper is None:
                    self.report(node, f"unknown script {node.name!r}")
                elif node.name in calls:
                    self.report(node, f"recursive call of {node.name!r}")
                elif len(calls) > 8:
                    self.report(node, "helper calls expand to too much code")
                else:
                    body = helper.body
                    if node.name in self.external:  # another file: its line numbers mean nothing here
                        body = [replace(n, line=node.line, col=node.col, end_col=node.end_col) for n in body]
                    expanded.extend(self._expand_calls(body, calls | {node.name}))
            else:
                expanded.append(node)
        return expanded

    def block(self, nodes, calls):
        nodes = self._expand_calls(nodes, calls)
        i = 0
        while i < len(nodes):
            node = nodes[i]
            if self._is_dialogue(node):
                j = i
                while j < len(nodes):
                    if self._is_dialogue(nodes[j]):
                        j += 1
                    elif (nodes[j].kind == "command" and nodes[j].name == "waitMs"
                          and any(self._is_dialogue(n) for n in nodes[j + 1:]
                                  if not (n.kind == "command" and n.name == "waitMs"))
                          and j + 1 < len(nodes)
                          and (self._is_dialogue(nodes[j + 1])
                               or (nodes[j + 1].kind == "command" and nodes[j + 1].name == "waitMs"))):
                        j += 1
                    else:
                        break
                # Do not swallow trailing waitMs at the end of a dialogue run.
                while j > i and nodes[j - 1].kind == "command" and nodes[j - 1].name == "waitMs":
                    j -= 1
                run = nodes[i:j]
                raw, summary = self.conversation(run)
                if raw:
                    culprit = next((n for n in run if n.kind == "say" and not self.line_encodes(n.text)), run[0])
                    self.show_text(culprit, raw, summary)
                i = j
                continue
            if node.kind == "if":
                self.conditional(node, calls)
            else:
                self.command(node, calls)
            i += 1

    def call(self, node, name, calls):
        """Helpers are inlined."""
        helper = self.helpers.get(name)
        if helper is None:
            self.report(node, f"unknown script {name!r}")
        elif name in calls:
            self.report(node, f"recursive call of {name!r}")
        elif len(calls) > 8 or len(self.code) > 4096:
            self.report(node, "helper calls expand to too much code")
        else:
            caller, self.file = self.file, helper.file
            self.block(helper.body, calls | {name})
            self.file = caller

    def conditional(self, node, calls):
        number = self.flag(node, node.args[0])
        skip, done = self.label(), self.label()
        self.emit(f"CHECK_EVENTID {number}", command(EV_EVCHECK, 1, number))
        branch = 0 if node.name == "is" else 1  # BEQ skips when unset, BNE when set
        self.emit(f"{'BEQ' if branch == 0 else 'BNE'} L{skip}", command(EV_BRANCH, branch, skip, [0x0C]))
        if node.name == "once":
            self.emit(f"ENUT {number}", command(EV_EVSET, 9, number))
        self.block(node.body, calls)
        if node.orelse is not None:
            self.emit(f"GOTO L{done}", command(EV_GOTO, 0, done))
        self.emit(f"LABEL L{skip}", command(EV_LABEL, 0, skip))
        if node.orelse is not None:
            self.block(node.orelse, calls)
            self.emit(f"LABEL L{done}", command(EV_LABEL, 0, done))

    def command(self, node, calls):
        name, args = node.name, node.args
        if name not in COMMANDS:
            if INCOMPATIBLE.match(name):
                self.report(node, f"+{name} is not GBA compatible (no timers or dynamic arrays)")
            else:
                self.report(node, f"unknown command +{name}")
            return
        if any(a.startswith(("[", "{")) for a in args):
            self.report(node, "arrays and objects are not GBA compatible")
            return
        params = COMMANDS[name][0]
        required = sum(not p.endswith("?") for p in params)
        if not required <= len(args) <= len(params):
            self.report(node, f"+{name}({', '.join(params)}) got {len(args)} argument(s)")
            return
        if name == "loadUnits":
            wave = unquote(args[0])
            if wave not in self.context.waves:
                self.report(node, f"unknown wave {wave!r}")
                return
            self.emit(f"LOAD1 {wave}", command(EV_LOADUNIT, 0, 1, [self.env.unit_group(wave)]))
            self.emit("ENUN", command(EV_ENUN))
            groups = getattr(self.env, "groups", None)
            asmc = groups[wave].get("item_uses_asmc") if groups and wave in groups else None
            if asmc is not None:
                self.emit(f"ASMC itemUses {wave}", command(0x0D, 0, 0, [asmc | 1]))
            basmc = groups[wave].get("bonuses_asmc") if groups and wave in groups else None
            if basmc is not None:
                self.emit(f"ASMC bonuses {wave}", command(0x0D, 0, 0, [basmc | 1]))
            self.stage.append({"line": node.line, "speaker": None, "emote": "normal",
                               "portrait": None, "pages": [], "cast": [],
                               "action": f"+loadUnits({wave})", "event": {"kind": "loadUnits", "wave": wave}})
        elif name in ("moveUnit", "moveUnitAsync"):
            unit = self.unit(node, args[0])
            mpos = self.marker_pos(args[1])
            if mpos is not None:
                x, y = mpos
                if len(args) > 3:
                    self.report(node, f"+{name}(unit, marker, speed?) takes at most 3 arguments")
                    return
                speed = self.number(node, args[2], 0, 255, "speed") if len(args) == 3 else 0
            else:
                if len(args) < 3:
                    self.report(node, f"+{name} needs (unit, x, y) or (unit, marker) — unknown marker {unquote(args[1])!r}")
                    return
                x, y = self.tile(node, args[1], args[2])
                speed = self.number(node, args[3], 0, 255, "speed") if len(args) >= 4 else 0
            if unit:
                self.emit(f"MOVE {speed} {unquote(args[0])} ({x},{y})",
                          command(EV_MOVEUNIT, 0, speed, [unit["character"] | (x | y << 8) << 16]))
                if name == "moveUnit":
                    self.emit("ENUN", command(EV_ENUN))
                self.stage.append({"line": node.line, "speaker": None, "emote": "normal",
                                   "portrait": None, "pages": [], "cast": [],
                                   "action": f"+{name}({unquote(args[0])}, {x}, {y}{f', {speed}' if speed else ''})",
                                   "event": {"kind": "moveUnit", "unit": unquote(args[0]).lower(), "x": x, "y": y}})
        elif name == "waitUnits":
            self.emit("ENUN", command(EV_ENUN))
        elif name in ("removeUnit", "hideUnit", "showUnit"):
            unit = self.unit(node, args[0])
            if unit:
                sub, mnem = {"removeUnit": (0xF, "DISA"), "hideUnit": (0x0, "REMU"), "showUnit": (0x1, "REVEAL")}[name]
                self.emit(f"{mnem} {unquote(args[0])}", command(EV_CHANGESTATE, sub, unit["character"]))
        elif name in ("giveGold", "takeGold"):
            amount = self.number(node, args[0], 1, 999999, "gold")
            if len(args) >= 2:
                unit = self.unit(node, args[1])
                if not unit:
                    return
                char_id = unit["character"]
            else:
                char_id = 0xFFFF
            sub, mnem = (1, "GIVEITEMTOMAIN") if name == "giveGold" else (2, "TAKEGOLD")
            self.emit(f"SVAL 3 {amount}", command(EV_SVAL, 0, 3, [amount]))
            self.emit(f"{mnem} {char_id:#x}", command(EV_GIVEITEM, sub, char_id))
        elif name == "giveItem":
            unit = self.unit(node, args[0])
            iid = self.item_id(node, args[1])
            if unit:
                self.emit(f"SVAL 3 {iid}", command(EV_SVAL, 0, 3, [iid]))
                self.emit(f"GIVEITEMTO {unquote(args[0])}", command(EV_GIVEITEM, 0, unit["character"]))
        elif name == "takeItem":
            unit = self.unit(node, args[0])
            iid = self.item_id(node, args[1])
            if unit:
                asmc = getattr(self.env, "take_item_asmc", lambda: 0)()
                self.emit(f"SVAL 1 {unit['character']}", command(EV_SVAL, 0, 1, [unit["character"]]))
                self.emit(f"SVAL 3 {iid}", command(EV_SVAL, 0, 3, [iid]))
                self.emit(f"ASMC TakeItem ({unquote(args[0])}, {iid})", command(EV_ASMC, 0, 0, [asmc]))
        elif name == "camera":
            if len(args) == 1:
                mpos = self.marker_pos(args[0])
                if mpos is not None:
                    x, y = mpos
                    self.emit(f"CAMERA ({x},{y})  ; {unquote(args[0])}", command(EV_CAMERA, 0, x | y << 8))
                    self.stage.append({"line": node.line, "speaker": None, "emote": "normal",
                                       "portrait": None, "pages": [], "cast": [],
                                       "action": f"+camera({unquote(args[0])} -> {x}, {y})",
                                       "event": {"kind": "camera", "x": x, "y": y}})
                else:
                    unit = self.unit(node, args[0])
                    if unit:
                        self.emit(f"CUMO_CHAR {unquote(args[0])}", command(EV_CAMERA, 1, unit["character"]))
                        self.stage.append({"line": node.line, "speaker": None, "emote": "normal",
                                           "portrait": None, "pages": [], "cast": [],
                                           "action": f"+camera({unquote(args[0])})",
                                           "event": {"kind": "camera", "unit": unquote(args[0]).lower()}})
            else:
                x, y = self.tile(node, *args)
                self.emit(f"CAMERA ({x},{y})", command(EV_CAMERA, 0, x | y << 8))
                self.stage.append({"line": node.line, "speaker": None, "emote": "normal",
                                   "portrait": None, "pages": [], "cast": [],
                                   "action": f"+camera({x}, {y})",
                                   "event": {"kind": "camera", "x": x, "y": y}})
        elif name == "waitMs":
            ms = self.number(node, args[0], 0, 60000, "ms")
            frames = max(1, round(ms * 60 / 1000))
            self.emit(f"STAL {frames}", command(EV_STALL, 0, frames))
            self.stage.append({"line": node.line, "speaker": None, "emote": "normal",
                               "portrait": None, "pages": [], "cast": [],
                               "action": f"+waitMs({ms})", "event": {"kind": "wait", "ms": ms}})
        elif name in ("fadeIn", "fadeOut"):
            speed = self.number(node, args[0], 1, 64, "speed") if args else 16
            out = name == "fadeOut"
            self.emit(f"{'FADI' if out else 'FADU'} {speed}", command(EV_FADE, int(out), speed))
            self.stage.append({"line": node.line, "speaker": None, "emote": "normal",
                               "portrait": None, "pages": [], "cast": [],
                               "action": f"+{name}({speed})", "event": {"kind": name, "speed": speed}})
        elif name == "setBackground":
            raw_arg = unquote(args[0]).strip()
            key = re.sub(r"[^a-z0-9]+", "_", raw_arg.lower()).strip("_")
            if key in BACKGROUND_IDS:
                bg = BACKGROUND_IDS[key]
            else:
                bg = self.number(node, args[0], 0, len(BACKGROUND_NAMES) - 1, "bg")
            self.emit(f"SVAL s2, {bg}", command(EV_SVAL, 0, 2, [bg]))
            self.emit(f"CALL SetBackground ({bg})", command(EV_CALL, 0, 0, [EVENT_SET_BG]))
            self.in_bg = True
            self.stage.append({"line": node.line, "speaker": None, "emote": "normal",
                               "portrait": None, "pages": [], "cast": [],
                               "action": f"+setBackground({BACKGROUND_NAMES[bg] if 0 <= bg < len(BACKGROUND_NAMES) else bg})",
                               "event": {"kind": "setBackground", "bg": bg}})
        elif name == "clearBackground":
            self.emit("CALL ClearBackground", command(EV_CALL, 0, 0, [EVENT_CLEAR_BG]))
            self.in_bg = False
            self.stage.append({"line": node.line, "speaker": None, "emote": "normal",
                               "portrait": None, "pages": [], "cast": [],
                               "action": "+clearBackground()", "event": {"kind": "clearBackground"}})
        elif name == "playBgm":
            song = self.number(node, args[0], 0, 0x3FF, "song")
            self.emit(f"MUSC {song}", command(EV_MUSIC, 0, song))
        elif name in ("setFlag", "setGlobalFlag"):
            number = self.flag(node, unquote(args[0]), name == "setGlobalFlag")
            self.emit(f"ENUT {number}", command(EV_EVSET, 9, number))
        elif name == "nextChapter":
            self.next_chapter(node, args)
        elif name == "loadMap":
            self.load_map(node, args)
        else:
            self.choice(node, args, calls)

    def load_map(self, node, args):
        def current_slot():
            t = self.context.current_chapter
            if t and t in self.context.chapters:
                s = self.context.chapters[t]
                if s is None:
                    self.report(node, f"chapter {t!r} has no ROM slot, so it cannot be loaded yet")
                    return None, None
                return s, t
            return 0, t or "current"

        def resolve_chapter(raw):
            t = unquote(raw)
            if t in self.context.chapters:
                s = self.context.chapters[t]
                if s is None:
                    self.report(node, f"chapter {t!r} has no ROM slot, so it cannot be loaded yet")
                    return None, None
                return s, t
            if re.fullmatch(r"0x[0-9a-fA-F]+|\d+", t):
                return self.number(node, t, 0, 0x4E, "chapter slot"), t
            self.report(node, f"unknown chapter {t!r}")
            return None, None

        if len(args) == 0:
            slot, target = current_slot()
            if slot is None:
                return
            x, y = 0, 0
        elif len(args) == 1:
            mpos = self.marker_pos(args[0])
            if mpos is not None:
                slot, target = current_slot()
                if slot is None:
                    return
                x, y = mpos
            else:
                slot, target = resolve_chapter(args[0])
                if slot is None:
                    return
                x, y = 0, 0
        elif len(args) == 2:
            mpos = self.marker_pos(args[1])
            if mpos is not None:
                slot, target = resolve_chapter(args[0])
                if slot is None:
                    return
                x, y = mpos
            else:
                slot, target = current_slot()
                if slot is None:
                    return
                x = self.number(node, args[0], 0, 63, "camera x")
                y = self.number(node, args[1], 0, 63, "camera y")
        else:
            slot, target = resolve_chapter(args[0])
            if slot is None:
                return
            x = self.number(node, args[1], 0, 63, "camera x")
            y = self.number(node, args[2], 0, 63, "camera y")
        self.emit(f"SVAL 0xB ({x}, {y})", command(EV_SVAL, 0, 0xB, [x | (y << 16)]))
        self.emit(f"LOMA {slot}  ; {target}", command(EV_LOMA, 0, slot))

    def next_chapter(self, node, args):
        target = unquote(args[0])
        if len(args) > 1 and args[1] != "noSave":
            self.report(node, "the second argument of +nextChapter is noSave")
        if target == "title":
            self.emit("MNTS", command(EV_CHANGECHAPTER, 0, 0))
            return
        if target not in self.context.chapters:
            self.report(node, f"unknown chapter {target!r}")
            return
        slot = self.context.chapters[target]
        if slot is None:
            self.report(node, f"chapter {target!r} has no ROM slot, so it cannot be built yet")
            return
        sub = 3 if len(args) > 1 else 2
        self.emit(f"{'MNC3' if sub == 3 else 'MNC2'} {slot}  ; {target}",
                  command(EV_CHANGECHAPTER, sub, slot))

    def choice(self, node, args, calls):
        speaker = None
        if args and not args[0].startswith('"'):
            speaker, args = args[0], args[1:]
        if not args or not re.fullmatch(r'".*"', args[0]):
            self.report(node, '+showChoice needs a quoted prompt')
            return
        options = []
        for label, target in zip(args[1::2], args[2::2]):
            if not (re.fullmatch(r'"[^"]*"', label)
                    and re.fullmatch(r"(?:(?:flag|global):)?[\w-]+", target)):
                self.report(node, f'an option is "Label", target; got {label}, {target}')
                return
            options.append((label[1:-1], target))
        if len(args) % 2 == 0 or not 2 <= len(options) <= 4:
            self.report(node, "+showChoice needs 2 to 4 options")
            return
        if speaker is None:
            speaker = self.stage[-1]["speaker"] if self.stage else next(
                (n for n, u in self.context.units.items() if u.get("portrait")), "")
        face = self.face(node, speaker)
        prompt = unquote(args[0])
        self.pages(node, prompt)
        if len(prompt) > LINE_WIDTH:
            self.report(node, f"a choice prompt is one line of at most {LINE_WIDTH} characters")
        yes_no = [label.lower() for label, _ in options] == ["yes", "no"]
        self.stage.append({"line": node.line, "speaker": speaker, "emote": "normal",
                           "portrait": face or None, "pages": [prompt],
                           "options": [label for label, _ in options],
                           "cast": [{"slot": "midLeft", "speaker": speaker, "portrait": face or None}]})
        end = self.label()
        for i, (label, target) in enumerate(options[:-1]):
            question = "" if yes_no else f"{label}?"
            if len(question) > 24:
                self.report(node, f"option label {label!r} is too long (23 characters)")
            text = f"{prompt[:LINE_WIDTH]}\x01{question[:24]}".encode("ascii", "replace")
            raw = bytes([FACE_SLOTS[0], TEXT_LOADFACE, face & 0xFF, (face >> 8) + 1, FACE_SLOTS[0]]) + text + bytes([TEXT_YES])
            self.show_text(node, raw, f"choice: {prompt} {question}")
            following = self.label()
            self.emit("SVAL s7 1", command(EV_SVAL, 0, 7, [1]))
            self.emit(f"BNE L{following}", command(EV_BRANCH, 1, following, [0x0C | 7 << 16]))
            self.option(node, target, calls)
            self.emit(f"GOTO L{end}", command(EV_GOTO, 0, end))
            self.emit(f"LABEL L{following}", command(EV_LABEL, 0, following))
        self.option(node, options[-1][1], calls)
        self.emit(f"LABEL L{end}", command(EV_LABEL, 0, end))

    def option(self, node, target, calls):
        kind, _, name = target.rpartition(":")
        if kind:
            number = self.flag(node, name, kind == "global")
            self.emit(f"ENUT {number}", command(EV_EVSET, 9, number))
        elif target != "none":
            self.call(node, target, calls)

    def compile(self, script, prefix=(), suffix=()):
        """Returns (event words, [(offset, mnemonic, words)]).

        `prefix`/`suffix` wrap the body with raw instructions (the victory guard).
        """
        self.code, self.listing, self.labels = list(prefix), [], 0
        self.file = script.file
        self.in_bg = False
        self.block(script.body, {script.name})
        self.code += suffix
        self.emit("ENDA", command(EV_END))
        return self.code, self.listing


class PreviewEnv:
    """Placeholder addresses and message ids for linting."""

    def __init__(self):
        self.messages = []

    def unit_group(self, name):
        return 0

    def message(self, raw):
        self.messages.append(raw)
        return SCRIPT_MESSAGES.start + len(self.messages) - 1


def lint(source, context, library=(), filename=""):
    """Check one file. `library` holds Scripts of other files (for helpers).

    Returns {"diagnostics", "stage", "scripts"} ready for JSON.
    """
    scripts, diagnostics = parse(source, filename)
    helpers = {s.name: s for s in library}
    helpers.update({s.name: s for s in scripts})
    env = PreviewEnv()
    compiler = Compiler(context, helpers, env)
    compiler.external = {s.name for s in library} - {s.name for s in scripts}
    compiled = []
    for script in scripts:
        if script.trigger:
            check_trigger(compiler, script)
        stage_start = len(compiler.stage)
        _, listing = compiler.compile(script)
        script_stage = compiler.stage[stage_start:]
        compiled.append({"name": script.name, "trigger": script.trigger, "line": script.line,
                         "stage": script_stage,
                         "code": [{"offset": offset * 4, "text": name,
                                   "words": [f"{w:08X}" for w in words]}
                                  for offset, name, words in listing]})
    # Helpers are compiled both alone and inlined: keep one copy of each finding.
    seen, result = set(), []
    for entry in diagnostics + compiler.diagnostics:
        key = (entry.line, entry.col, entry.message.split(": using free")[0])
        if entry.file == filename and key not in seen:
            seen.add(key)
            result.append(entry.json())
    stage = {entry["line"]: entry for entry in compiler.stage}
    return {"diagnostics": sorted(result, key=lambda d: (d["line"], d["col"])),
            "stage": [stage[line] for line in sorted(stage)], "scripts": compiled}


def check_trigger(compiler, script):
    """Validate a header's arguments. Returns (kind, flag, packed argument word) or None."""
    if not script.args:
        return None
    node = Node("command", script.line, 1, script.end_col)
    compiler.file = script.file
    args = script.args
    if script.trigger == "area":
        x1, y1 = compiler.tile(node, args[0], args[1])
        x2, y2 = compiler.tile(node, args[2], args[3])
        flag = (compiler.flag(node, args[4]) if len(args) > 4
                else compiler.flag(node, f"{script.name}_done", quiet=True))
        return "area", flag, x1 | y1 << 8 | x2 << 16 | y2 << 24
    if script.trigger == "action":
        x, y = compiler.tile(node, args[0], args[1])
        flag = (compiler.flag(node, args[2]) if len(args) > 2
                else compiler.flag(node, f"{script.name}_done", quiet=True))
        return "action", flag, x | y << 8
    if script.trigger == "turn":
        turn = compiler.number(node, args[0], 1, 255, "turn")
        faction = args[1] if len(args) > 1 else "blue"
        if faction not in FACTIONS:
            compiler.report(node, f"phase must be {', '.join(FACTIONS)}")
        return "turn", 0, turn | FACTIONS.get(faction, 0) << 16
    compiler.report(node, "#load@ takes no arguments")
    return None


# ----- project context ------------------------------------------------------

def vanilla_speakers(base_rom=None):
    """(character units by lower-case name, portrait ids, text encodability test) from the ROM."""
    sys.path.insert(0, str(ROOT / "server"))
    import rom_assets
    if base_rom and not Path(rom_assets.base_rom_path()).is_file():
        os.environ["FE8_US_ROM"] = str(base_rom)
    speakers = {}
    for entry in rom_assets.characters():
        key = entry["name"].lower()
        if entry["portraitId"] and key not in speakers:
            speakers[key] = {"character": entry["id"], "portrait": entry["portraitId"]}
    import build_rom
    codes = build_rom.huffman_codes(rom_assets.load())

    def encodable(raw):
        try:
            build_rom.huffman_encode(codes, raw + b"\0")
        except build_rom.BuildError:
            return False
        return True

    def unencodable_detail(raw):
        return build_rom.find_unencodable(codes, raw + b"\0")

    return speakers, set(rom_assets.portrait_ids()), encodable, unencodable_detail


def _load(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


def script_files(project):
    return sorted((Path(project) / "scripts").glob("*.rpgscript"))


def chapter_file(chapter_id, chapter):
    """Stem of the script file that belongs to a chapter."""
    return chapter.get("rpgscript") or chapter_id


def read_script(path):
    return path.read_text(encoding="utf-8-sig").replace("\r\n", "\n")


def project_context(project, speakers, chapter_id=None):
    """Context for one chapter, or the union of all chapters when chapter_id is None."""
    project = Path(project)
    units, portraits, encodable, *rest = speakers
    unencodable_detail = rest[0] if rest else None
    units = dict(units)
    for key, unit in _load(project / "units.json", {}).get("units", {}).items():
        units[key.lower()] = unit
    custom_portraits = _load(project / "portraits.json", {}).get("portraits", {})
    if isinstance(custom_portraits, dict):
        portraits = set(portraits) | {int(k) for k in custom_portraits if str(k).isdigit()}
    campaign = _load(project / "campaign.json", {})
    items = {}
    for key, entry in _load(project / "items.json", {}).get("items", {}).items():
        if isinstance(entry, dict) and isinstance(entry.get("id"), int):
            items[key.lower()] = entry["id"]
    context = Context(units=units, portraits=portraits, waves={"player"},
                      items=items, current_chapter=chapter_id,
                      encodable=encodable, unencodable_detail=unencodable_detail)
    flags = campaign.get("flags", {})
    if isinstance(flags, dict):
        context.global_flags = {k: v for k, v in flags.items() if v in GLOBAL_FLAGS}
    for key in campaign.get("chapters", []):
        chapter = _load(project / "chapters" / f"{key}.json", {})
        context.chapters[key] = None if chapter.get("kind") == "cutscene" else chapter.get("rom_chapter")
        if chapter_id not in (None, key):
            continue
        mapped = chapter.get("map")
        if isinstance(mapped, str):
            mapped = _load(project / "maps" / f"{mapped}.json", {})
        if chapter_id == key and mapped:
            context.map_size = (mapped.get("width", 64), mapped.get("height", 64))
        if mapped:
            for mk in mapped.get("markers", []):
                if isinstance(mk, dict) and isinstance(mk.get("name"), str) and isinstance(mk.get("x"), int) and isinstance(mk.get("y"), int):
                    context.markers[mk["name"].strip().lower()] = (mk["x"], mk["y"])
        context.waves |= set(chapter.get("waves", {}))
        context.flags.update(chapter.get("flags", {}))
    return context


# ----- rpgscript-vs catalog -------------------------------------------------

def catalog_source():
    lines = [
        "// Generated by `python tools/rpgscript_fe8.py --catalog`. Do not edit.",
        "// Command list for the rpgscript-vs language server. Set in VS Code / Cursor:",
        '//   "rpgscript.sceneCommandsPath": "${workspaceFolder}/tools/fe8-scene-commands.ts"',
        '//   "rpgscript.scriptsRoot": "${workspaceFolder}/projects"',
        "",
    ]
    # rpgscript turns dialogue lines and +:helper() calls into these commands.
    implicit = {"playDialogue": (("speaker", "text"), 'A dialogue line: `Speaker&emote: "Text"`.'),
                "callScript": (("script",), "Run a helper script: `+:name()`.")}
    commands = {**implicit, **COMMANDS}
    for name, (params, doc) in commands.items():
        seen, typed = {}, []
        for index, param in enumerate(params):
            base = param.rstrip("?")
            seen[base] = seen.get(base, 0) + 1
            unique = base if params.count(base) + params.count(f"{base}?") == 1 else f"{base}{seen[base]}"
            optional = all(p.endswith("?") for p in params[index:])
            typed.append(f"{unique}{'?' if optional else ''}: string")
        lines += [f"/** {doc.replace('*/', '* /')} */",
                  f"const {name} = ({', '.join(typed)}) => {{}};", ""]
    lines += ["export const commands = {", *[f"  {name}," for name in commands], "};", ""]
    return "\n".join(lines)


if __name__ == "__main__":
    if sys.argv[1:] != ["--catalog"]:
        sys.exit("usage: python tools/rpgscript_fe8.py --catalog")
    CATALOG_FILE.write_text(catalog_source(), encoding="utf-8", newline="\n")
    print(f"wrote {CATALOG_FILE}")
