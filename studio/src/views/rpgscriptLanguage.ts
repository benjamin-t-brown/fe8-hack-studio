/** CodeMirror 6 support for the FE8 RPGScript subset: highlighting, theme, completion and hover docs. */
import { Completion, CompletionContext, CompletionResult } from "@codemirror/autocomplete";
import { HighlightStyle, StreamLanguage, StringStream, syntaxHighlighting } from "@codemirror/language";
import { EditorView, hoverTooltip, Tooltip } from "@codemirror/view";
import { tags } from "@lezer/highlight";
import { assetUrl, ScriptCatalog } from "../api";
import { el } from "../ui/components";

interface State {
  inBlockString: boolean;
}

function token(stream: StringStream): string | null {
  if (stream.sol()) stream.eatSpace();
  if (stream.eatSpace()) return null;
  const start = stream.string.slice(0, stream.pos).trim() === "";
  if (stream.match("//")) {
    stream.skipToEnd();
    return "comment";
  }
  if (start && stream.match(/^#\w+@[\w-]*/)) return "heading";
  if (start && stream.match(/^@[\w-]+/)) return "heading";
  if (stream.match(/^\+?\?\w+/)) return "keyword";
  if (stream.match(/^\+:[\w-]+/)) return "labelName";
  if (stream.match(/^\+\w+(?=\s*\()/)) return "typeName";
  if (stream.match(/^"(?:[^"\\]|\\.)*"?/)) return "string";
  if (stream.match(/^&\s*\w*/)) return "atom";
  // Speaker: the text before `:` or `&emote:` that introduces a quoted line.
  if (stream.match(/^[^:"&+?#@(){},]+(?=\s*(?:&\s*\w*\s*)?:\s*")/)) return "propertyName";
  if (stream.match(/^-?(?:0x[0-9a-fA-F]+|\d+)\b/)) return "number";
  if (stream.match(/^[{}()]/)) return "bracket";
  if (stream.match(/^[\w-]+/)) return null;
  stream.next();
  return null;
}

const language = StreamLanguage.define<State>({
  name: "rpgscript",
  startState: () => ({ inBlockString: false }),
  token,
  languageData: { commentTokens: { line: "//" }, closeBrackets: { brackets: ["(", "{", '"'] } },
});

const highlight = HighlightStyle.define([
  { tag: tags.comment, color: "#8090b8", fontStyle: "italic" },
  { tag: tags.heading, color: "#ffe878", fontWeight: "bold" },
  { tag: tags.keyword, color: "#ff9860", fontWeight: "bold" },
  { tag: tags.labelName, color: "#c8a0ff" },
  { tag: tags.typeName, color: "#58d8e8" },
  { tag: tags.string, color: "#f0ead8" },
  { tag: tags.atom, color: "#ff90c0" },
  { tag: tags.propertyName, color: "#80e890", fontWeight: "bold" },
  { tag: tags.number, color: "#a8c8ff" },
  { tag: tags.bracket, color: "#c8d0e8" },
]);

const theme = EditorView.theme(
  {
    "&": { backgroundColor: "#101830", color: "#e8ecf8", height: "100%", fontSize: "14px" },
    ".cm-content": { caretColor: "#48d8c8", fontFamily: "ui-monospace, Consolas, monospace" },
    ".cm-cursor": { borderLeftColor: "#48d8c8", borderLeftWidth: "2px" },
    ".cm-activeLine, .cm-activeLineGutter": { backgroundColor: "#22326080" },
    "&.cm-focused .cm-selectionBackground, .cm-selectionBackground": { backgroundColor: "#3e5a9c" },
    ".cm-gutters": { backgroundColor: "#182448", color: "#7888b0", border: "none" },
    ".cm-tooltip": { backgroundColor: "#223260", color: "#f0f2fa", border: "2px solid #3e5a9c" },
    ".cm-tooltip-autocomplete ul li[aria-selected]": { backgroundColor: "#587094", color: "#fff" },
  },
  { dark: true },
);

export const rpgscript = [language, syntaxHighlighting(highlight), theme];

/** `seth` -> `Seth`; unit names are matched case-insensitively by the compiler. */
export const displayName = (name: string) => name.replace(/(^|[\s_-])([a-z])/g, (_, a, b) => a + b.toUpperCase());

function portraitImage(id: number, slug?: string | null): HTMLImageElement {
  return el("img", { class: "fe-portrait-thumb", src: assetUrl.portrait(id, slug), alt: `portrait ${id}`, width: "80", height: "72" });
}

function backgroundImage(id: number): HTMLImageElement {
  return el("img", { class: "fe-portrait-thumb", src: assetUrl.background(id), alt: `background ${id}`, width: "180", height: "120" });
}

/** Values completed for argument `index` of a command. */
function argumentOptions(catalog: ScriptCatalog, command: string, args: string[], slug?: string | null): Completion[] {
  const index = args.length - 1;
  const list = (values: string[], type: string) => values.map((label) => ({ label, type }));
  const units = () => catalog.units.map((u) => ({ label: u.name, type: "variable", boost: u.project ? 2 : 0 }));
  const portraitUnits = () =>
    catalog.units
      .filter((u) => u.portrait)
      .map((u) => ({
        label: displayName(u.name),
        type: "class",
        detail: `portrait ${u.portrait}`,
        info: () => portraitImage(u.portrait!, slug),
        boost: u.project ? 2 : 0,
      }));
  const slots = () => list(catalog.portraitSlots ?? [], "enum");
  const markers = () =>
    (catalog.markers ?? []).map((m) => ({
      label: m.name,
      type: "constant",
      detail: `(${m.x}, ${m.y})`,
      boost: 3,
    }));
  if (command === "loadUnits" && index === 0) return list(catalog.waves, "variable");
  if ((command === "moveUnit" || command === "moveUnitAsync") && index === 0) return units();
  if ((command === "moveUnit" || command === "moveUnitAsync") && index === 1) return markers();
  if (command === "camera" && index === 0) return [...markers(), ...units()];
  if ((command === "removeUnit" || command === "hideUnit" || command === "showUnit" || command === "giveItem" || command === "takeItem") && index === 0) return units();
  if ((command === "giveItem" || command === "takeItem") && index === 1) return list(catalog.items ?? [], "constant");
  if ((command === "giveGold" || command === "takeGold") && index === 1) return units();
  if (command === "loadMap" && index === 0) return [...markers(), ...list(catalog.chapters, "constant")];
  if (command === "loadMap" && index === 1) return markers();
  if ((command === "showPortrait" || command === "movePortrait") && index === 0) return portraitUnits();
  if ((command === "showPortrait" || command === "movePortrait") && index === 1) return slots();
  if (command === "removePortrait" && index === 0) return [...portraitUnits(), ...slots()];
  if (command === "setBackground" && index === 0) {
    return (catalog.backgrounds ?? []).map((b) => ({
      label: b.key,
      type: "enum",
      detail: `${b.name} (#${b.id})`,
      info: () => backgroundImage(b.id),
    }));
  }
  if (command === "setFlag") return list(catalog.flags, "constant");
  if (command === "setGlobalFlag") return list(catalog.globalFlags, "constant");
  if (command === "nextChapter") return list(index === 0 ? [...catalog.chapters, "title"] : ["noSave"], "constant");
  // Choices are `"Label", target` pairs: a target follows a quoted label (the prompt comes first).
  if (command === "showChoice" && args.filter((a) => a.trim().startsWith('"')).length > 1 && args[index - 1]?.trim().startsWith('"')) {
    return [...list(catalog.helpers, "function"), ...list(["none", "flag:", "global:"], "keyword")];
  }
  return [];
}

export function rpgscriptCompletion(getCatalog: () => ScriptCatalog | null, slug?: string | null) {
  return (context: CompletionContext): CompletionResult | null => {
    const catalog = getCatalog();
    if (!catalog) return null;
    const line = context.state.doc.lineAt(context.pos);
    const before = line.text.slice(0, context.pos - line.from);
    if (/^\s*\/\//.test(before)) return null;
    const result = (length: number, options: Completion[]): CompletionResult | null =>
      options.length ? { from: context.pos - length, options, validFor: /^[\w-]*$/ } : null;
    const docHelpers = [...context.state.doc.toString().matchAll(/^\s*@([\w-]+)\s*$/gm)]
      .map((m) => m[1])
      .filter((n) => n !== "this");
    const helpers = [...new Set([...catalog.helpers, ...docHelpers])];
    let match: RegExpMatchArray | null;

    if ((match = before.match(/\?(?:once|is|isnot)\(\s*([\w-]*)$/))) {
      return result(match[1].length, [...catalog.flags, ...catalog.globalFlags].map((label) => ({ label, type: "constant" })));
    }
    if ((match = before.match(/\+\?(\w*)$/))) {
      return result(
        match[1].length,
        catalog.conditionals.map((c) => ({ label: c.name, type: "keyword", info: c.doc, apply: c.name === "else" ? "else:{" : `${c.name}(` })),
      );
    }
    if ((match = before.match(/\+:([\w-]*)$/))) {
      return result(match[1].length, helpers.map((n) => ({ label: n, type: "function", apply: `${n}()` })));
    }
    if ((match = before.match(/^\s*#(\w*)$/))) {
      return result(match[1].length, catalog.triggers.map((t) => ({ label: t, type: "keyword", apply: `${t}@` })));
    }
    if ((match = before.match(/\+(\w+)\(([^)]*)$/))) {
      const args = match[2].split(",");
      const typed = args[args.length - 1].replace(/^\s*(.*:)?/, "");
      const options = argumentOptions({ ...catalog, helpers }, match[1], args, slug);
      return typed || context.explicit || /[(,]\s*$/.test(before) ? result(typed.length, options) : null;
    }
    if ((match = before.match(/\+(\w*)$/))) {
      return result(
        match[1].length,
        catalog.commands.map((c) => ({
          label: c.name,
          type: "function",
          detail: `(${c.params.join(", ")})`,
          info: c.doc,
          apply: `${c.name}(`,
        })),
      );
    }
    if ((match = before.match(/^\s*[^"&:+#@?]+&(\w*)$/))) {
      return result(match[1].length, catalog.emotes.map((label) => ({ label, type: "enum" })));
    }
    if ((match = before.match(/^\s*([A-Za-z][\w ]*)$/)) && (match[1].length > 1 || context.explicit)) {
      return result(
        match[1].length,
        catalog.units
          .filter((u) => u.portrait)
          .map((u) => ({
            label: displayName(u.name),
            type: "class",
            detail: `portrait ${u.portrait}`,
            info: () => portraitImage(u.portrait!, slug),
            apply: `${displayName(u.name)}: "`,
            boost: u.project ? 2 : 0,
          })),
      );
    }
    return null;
  };
}

export function rpgscriptHover(getCatalog: () => ScriptCatalog | null, slug?: string | null) {
  return hoverTooltip((view, pos): Tooltip | null => {
    const catalog = getCatalog();
    if (!catalog) return null;
    const line = view.state.doc.lineAt(pos);
    const at = pos - line.from;
    const find = (pattern: RegExp) => {
      for (const m of line.text.matchAll(pattern)) {
        if (at >= m.index && at <= m.index + m[0].length) return m;
      }
      return null;
    };
    const tooltip = (m: RegExpMatchArray, ...body: Array<Node | string>): Tooltip => ({
      pos: line.from + m.index!,
      end: line.from + m.index! + m[0].length,
      create: () => ({ dom: el("div", { class: "fe-script-hover" }, ...body) }),
    });

    let m = find(/\+(\w+)(?=\()/g);
    if (m) {
      const command = catalog.commands.find((c) => c.name === m![1]);
      return command ? tooltip(m, el("strong", {}, `+${command.name}(${command.params.join(", ")})`), el("div", {}, command.doc)) : null;
    }
    m = find(/\?(\w+)/g);
    if (m) {
      const condition = catalog.conditionals.find((c) => c.name === m![1]);
      return condition ? tooltip(m, el("div", {}, condition.doc)) : null;
    }
    m = find(/[^+?:"&#@(){},]+/g);
    if (!m) return null;
    const word = m[0].trim().toLowerCase();
    const unit = catalog.units.find((u) => u.name === word);
    if (unit) {
      return tooltip(
        m,
        el("strong", {}, `${displayName(unit.name)} (${unit.project ? "project unit" : "base ROM"})`),
        unit.portrait ? portraitImage(unit.portrait, slug) : el("div", {}, "No portrait"),
      );
    }
    const mk = (catalog.markers ?? []).find((x) => x.name === word);
    if (mk) return tooltip(m, `Map marker "${mk.name}" → (${mk.x}, ${mk.y})`);
    if (catalog.waves.includes(word)) return tooltip(m, `Unit group "${word}"`);
    const slot = (catalog.portraitSlots ?? []).find((s) => s.toLowerCase() === word);
    if (slot) return tooltip(m, `Portrait slot "${slot}"`);
    const bg = (catalog.backgrounds ?? []).find(
      (b) => b.key === word || (/^\d+$/.test(word) && line.text.includes("+setBackground(") && b.id === Number(word)),
    );
    if (bg) {
      return tooltip(m, el("strong", {}, `${bg.name} (${bg.key}, #${bg.id})`), backgroundImage(bg.id));
    }
    if (catalog.flags.includes(word)) return tooltip(m, `Chapter flag "${word}"`);
    if (catalog.globalFlags.includes(word)) return tooltip(m, `Global flag "${word}"`);
    return null;
  });
}
