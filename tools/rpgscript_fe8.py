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
from dataclasses import dataclass, field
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
EV_CAMERA, EV_CHANGECHAPTER, EV_LOADUNIT, EV_MOVEUNIT, EV_ENUN = 0x26, 0x2A, 0x2C, 0x2F, 0x30

TEXT_NL, TEXT_A, TEXT_LOADFACE, TEXT_CLEARFACE, TEXT_YES = 0x01, 0x03, 0x10, 0x11, 0x18
FACE_SLOTS = (0x09, 0x0C)  # [OpenMidLeft], [OpenMidRight]
EMOTES = {
    "normal": b"", "smile": b"\x17", "closed": b"\x80\x1d",
    "half": b"\x80\x1e", "wink": b"\x80\x1f",
}

# name -> (parameters, documentation). "?" marks an optional parameter.
COMMANDS = {
    "loadUnits": (("wave",), "Spawn a unit group (`player` or a wave) and wait for it to arrive."),
    "moveUnit": (("unit", "x", "y"), "Walk a unit to a tile and wait."),
    "camera": (("xOrUnit", "y?"), "Pan the camera to a tile `(x, y)` or to a unit."),
    "waitMs": (("ms",), "Pause, in milliseconds (converted to 60 fps frames)."),
    "fadeIn": (("speed?",), "Fade in from black (speed 1-64, default 16)."),
    "fadeOut": (("speed?",), "Fade out to black (speed 1-64, default 16)."),
    "playBgm": (("song",), "Start a song by FE8 song id."),
    "setFlag": (("flag",), "Set a chapter flag."),
    "setGlobalFlag": (("flag",), "Set a permanent flag that carries across chapters."),
    "showChoice": (("speaker?", "prompt", "label1", "target1", "label2", "target2",
                    "label3?", "target3?", "label4?", "target4?"),
                   'Ask 2-4 options, each `"Label", target`. A target is a helper script, '
                   "`flag:name`, `global:name` or `none`. More than two options are asked one "
                   "at a time; cancelling or skipping picks the last."),
    "nextChapter": (("chapter", "noSave?"),
                    "End the chapter and go to a campaign chapter (or `title`)."),
}
CONDITIONALS = {
    "once": "`+?once(flag):{...}` runs the block only while the flag is unset, then sets it.",
    "is": "`+?is(flag):{...}` runs the block if the flag is set.",
    "isnot": "`+?isnot(flag):{...}` runs the block if the flag is not set.",
    "else": "`+?else:{...}` runs when the preceding condition was false.",
}
TRIGGERS = {"load": (0, 0), "area": (4, 5), "action": (2, 3), "turn": (1, 2)}  # argument counts
FACTIONS = {"blue": 0x00, "green": 0x40, "red": 0x80}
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
    encodable: object = None                       # bytes -> bool, the game's text tree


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
        self.file = ""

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
        if not 0 < portrait < 256 or (self.context.portraits is not None
                                      and portrait not in self.context.portraits):
            self.report(node, f"unknown portrait {portrait} for speaker {name!r}")
            return 0
        return portrait

    def number(self, node, value, low, high, label):
        if not re.fullmatch(r"-?(0x[0-9a-fA-F]+|\d+)", value) or not low <= int(value, 0) <= high:
            self.report(node, f"{label} must be a number {low}..{high}, got {value!r}")
            return low
        return int(value, 0)

    def tile(self, node, x, y):
        width, height = self.context.map_size or (64, 64)
        return (self.number(node, x, 0, width - 1, "x"), self.number(node, y, 0, height - 1, "y"))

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
        for part in text.split("\\n"):
            if len(part) > LINE_WIDTH:
                self.report(node, f"line is {len(part)} characters, the GBA box fits {LINE_WIDTH}: "
                                  "it will be re-wrapped", "warning")
            lines += wrap(part, LINE_WIDTH)
        if not lines:
            self.report(node, "empty dialogue")
            lines = ["..."]
        if len(lines) > limit:
            self.report(node, f"{len(lines)} lines do not fit one box of {PAGE_LINES}: "
                              "it will be split into pages", "warning")
        return ["\n".join(lines[i:i + PAGE_LINES]) for i in range(0, len(lines), PAGE_LINES)]

    def conversation(self, nodes):
        """One message for consecutive dialogue lines; at most two faces on screen."""
        raw, slots, active = bytearray(), [None, None], None
        recent = [1, 0]  # least recently used slot first
        summary = []
        for node in nodes:
            face = self.face(node, node.name)
            emote = node.emote.lower() or "normal"
            if emote not in EMOTES:
                self.report(node, f"unknown emote {node.emote!r} (use {', '.join(EMOTES)})")
                emote = "normal"
            pages = self.pages(node, node.text)
            self.stage.append({"line": node.line, "speaker": node.name, "emote": emote,
                               "portrait": face or None, "pages": pages})
            if face in slots:
                slot = slots.index(face)
                if active != slot:
                    raw.append(FACE_SLOTS[slot])
            else:
                slot = slots.index(None) if None in slots else recent[0]
                raw.append(FACE_SLOTS[slot])
                if slots[slot] is not None:
                    raw += bytes([TEXT_CLEARFACE, FACE_SLOTS[slot]])
                raw += bytes([TEXT_LOADFACE, face, 0x01, FACE_SLOTS[slot]])
                slots[slot] = face
            active = slot
            recent.remove(slot)
            recent.append(slot)
            smile = emote == "smile"
            raw += EMOTES[emote]
            encoded = [page.replace("\n", "\x01").encode("ascii") for page in pages]
            raw += b"\x03\x01".join(encoded)
            raw.append(TEXT_A)
            if smile:
                raw += EMOTES[emote]  # it is a toggle
            raw.append(TEXT_NL)
            summary.append(f"{node.name}: {pages[0].splitlines()[0]}")
        raw.pop()  # no newline after the last [A]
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
            self.report(node, "the game's text table cannot encode this text (some rare capitals "
                              "or symbols only exist next to certain letters): reword it")
            return
        msg = self.env.message(raw)
        self.emit("TEXTSTART", command(EV_SETTEXTTYPE))
        self.emit(f"TEXTSHOW {msg:#05x}  ; {summary[:60]}", command(EV_DISPLAYTEXT, 0, msg))
        self.emit("TEXTEND", command(EV_ENDTEXT))
        self.emit("REMA", command(EV_DISPLAYTEXT, 2))

    def block(self, nodes, calls):
        i = 0
        while i < len(nodes):
            node = nodes[i]
            if node.kind == "say":
                j = i
                while j < len(nodes) and nodes[j].kind == "say":
                    j += 1
                run = nodes[i:j]
                culprit = next((n for n in run if not self.line_encodes(n.text)), run[0])
                self.show_text(culprit, *self.conversation(run))
                i = j
                continue
            if node.kind == "if":
                self.conditional(node, calls)
            elif node.kind == "call":
                if node.args:
                    self.report(node, "helper arguments need dynamic values, which FE8 events lack")
                self.call(node, node.name, calls)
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
        elif name == "moveUnit":
            unit = self.unit(node, args[0])
            x, y = self.tile(node, args[1], args[2])
            if unit:
                self.emit(f"MOVE {unquote(args[0])} ({x},{y})",
                          command(EV_MOVEUNIT, 0, 0, [unit["character"] | (x | y << 8) << 16]))
                self.emit("ENUN", command(EV_ENUN))
        elif name == "camera":
            if len(args) == 1:
                unit = self.unit(node, args[0])
                if unit:
                    self.emit(f"CUMO_CHAR {unquote(args[0])}", command(EV_CAMERA, 1, unit["character"]))
            else:
                x, y = self.tile(node, *args)
                self.emit(f"CAMERA ({x},{y})", command(EV_CAMERA, 0, x | y << 8))
        elif name == "waitMs":
            frames = max(1, round(self.number(node, args[0], 0, 60000, "ms") * 60 / 1000))
            self.emit(f"STAL {frames}", command(EV_STALL, 0, frames))
        elif name in ("fadeIn", "fadeOut"):
            speed = self.number(node, args[0], 1, 64, "speed") if args else 16
            out = name == "fadeOut"
            self.emit(f"{'FADI' if out else 'FADU'} {speed}", command(EV_FADE, int(out), speed))
        elif name == "playBgm":
            song = self.number(node, args[0], 0, 0x3FF, "song")
            self.emit(f"MUSC {song}", command(EV_MUSIC, 0, song))
        elif name in ("setFlag", "setGlobalFlag"):
            number = self.flag(node, unquote(args[0]), name == "setGlobalFlag")
            self.emit(f"ENUT {number}", command(EV_EVSET, 9, number))
        elif name == "nextChapter":
            self.next_chapter(node, args)
        else:
            self.choice(node, args, calls)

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
                           "options": [label for label, _ in options]})
        end = self.label()
        for i, (label, target) in enumerate(options[:-1]):
            question = "" if yes_no else f"{label}?"
            if len(question) > 24:
                self.report(node, f"option label {label!r} is too long (23 characters)")
            text = f"{prompt[:LINE_WIDTH]}\x01{question[:24]}".encode("ascii", "replace")
            raw = bytes([FACE_SLOTS[0], TEXT_LOADFACE, face, 0x01, FACE_SLOTS[0]]) + text + bytes([TEXT_YES])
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
    compiled = []
    for script in scripts:
        if script.trigger:
            check_trigger(compiler, script)
        _, listing = compiler.compile(script)
        compiled.append({"name": script.name, "trigger": script.trigger, "line": script.line,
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

    return speakers, set(rom_assets.portrait_ids()), encodable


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
    units, portraits, encodable = speakers
    units = dict(units)
    for key, unit in _load(project / "units.json", {}).get("units", {}).items():
        units[key.lower()] = unit
    campaign = _load(project / "campaign.json", {})
    context = Context(units=units, portraits=portraits, waves={"player"}, encodable=encodable)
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
