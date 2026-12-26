/**
 * Cutscene Editor: the project's scripts/*.rpgscript files in CodeMirror 6, linted and
 * compiled by the server (tools/rpgscript_fe8.py), with a Sacred Stones stage that
 * follows the cursor line. Edits are a draft until saved (Ctrl+S).
 */
import { autocompletion, closeBrackets, closeBracketsKeymap, completionKeymap } from "@codemirror/autocomplete";
import { defaultKeymap, history, historyKeymap, indentWithTab } from "@codemirror/commands";
import { bracketMatching, indentUnit } from "@codemirror/language";
import { Diagnostic, linter, lintGutter, lintKeymap } from "@codemirror/lint";
import { highlightSelectionMatches, searchKeymap } from "@codemirror/search";
import { EditorState } from "@codemirror/state";
import { EditorView, highlightActiveLine, highlightActiveLineGutter, keymap, lineNumbers } from "@codemirror/view";
import { api, assetUrl, FolderNode, LintResult, ScriptCatalog, ScriptList, StageLine } from "../api";
import { AssetTreeNode, el, feAssetTree, feBadge, feButton, feWindow, showConfirmModal, showToast } from "../ui/components";
import { displayName, rpgscript, rpgscriptCompletion, rpgscriptHover } from "./rpgscriptLanguage";

interface Session {
  name: string | null;
  source: string;
  saved: string;
}

const sessions = new Map<string, Session>();
let editor: EditorView | null = null;
let activeSave: (() => Promise<boolean> | null) | null = null;

const isDirty = (s: Session) => s.name !== null && s.source !== s.saved;

window.addEventListener("beforeunload", (e) => {
  if ([...sessions.values()].some(isDirty)) e.preventDefault();
});

export function dropScriptSession(slug: string): void {
  sessions.delete(slug);
}

/** Save from outside the view (app bar). Null when the editor is not showing a script. */
export function saveActiveScript(): Promise<boolean> | null {
  return editor?.dom.isConnected && activeSave ? activeSave() : null;
}

/** Save this project's unsaved script, whichever view is showing. */
export async function savePendingScript(slug: string): Promise<void> {
  const session = sessions.get(slug);
  if (!session?.name || !isDirty(session)) return;
  const sent = session.source;
  await api.putScript(slug, session.name, sent);
  session.saved = sent;
}

/** The script file open in the editor. */
export function openScriptName(slug: string): string | null {
  return sessions.get(slug)?.name ?? null;
}

const message = (error: unknown) => (error instanceof Error ? error.message : String(error));
const fail = (error: unknown) => showToast(message(error), "danger");
const lastKey = (slug: string) => `fe-studio-script:${slug}`;

function template(name: string, chapter: string | null): string {
  if (!chapter) return `// Helper script: run it with +:${name}()\n@${name}\n  \n`;
  return `// Scene script for ${chapter}. #load@ replaces the chapter's opening script.\n#load@opening\n@this\n  +loadUnits(player)\n  \n`;
}

export function renderCutsceneEditor(slug: string | null, ready: Promise<unknown>): HTMLElement {
  editor?.destroy();
  editor = null;
  activeSave = null;
  const root = el("div", {}, feWindow("Cutscene Editor", [el("div", {}, slug ? "Loading…" : "Open a project in Project Select first.")]));
  if (!slug) return root;
  void (async () => {
    await ready;
    const [list, folders] = await Promise.all([api.listScripts(slug), api.getFolders(slug)]);
    let session = sessions.get(slug);
    if (!session) sessions.set(slug, (session = { name: null, source: "", saved: "" }));
    if (!isDirty(session)) {
      const last = session.name ?? window.localStorage.getItem(lastKey(slug));
      const found = list.scripts.find((s) => s.name === last) ?? list.scripts[0];
      const source = found ? (await api.getScript(slug, found.name)).source : "";
      Object.assign(session, { name: found?.name ?? null, source, saved: source });
    }
    if (!root.isConnected) return; // the user switched tabs while this was loading
    mount(root, slug, session, list, folders.scripts ?? []);
  })().catch((error) => {
    root.replaceChildren(feWindow("Cutscene Editor", [el("div", {}, `Could not load scripts: ${message(error)}`)]));
  });
  return root;
}

function mount(root: HTMLElement, slug: string, session: Session, list: ScriptList, folders: FolderNode[]): void {
  let catalog: ScriptCatalog | null = null;
  let result: LintResult | null = null;
  let tab: "stage" | "code" = "stage";
  let cursorLine = 1;
  let page = 0;
  let shownLine = -1;
  let folderSaves: Promise<unknown> = Promise.resolve();

  const title = el("strong", {});
  const status = el("span", {});
  const problems = el("div", { class: "fe-script-problems" });
  const preview = el("div", { class: "showcase-col" });
  const tabs = el("div", { class: "fe-tabs" });
  const editorHost = el("div", { class: "fe-script-editor" });

  const chapterOf = (name: string | null) => list.chapters.find((c) => c.script === name)?.id ?? null;

  const renderStatus = () => {
    const chapter = chapterOf(session.name);
    title.textContent = session.name ? `${session.name}.rpgscript` : "No script loaded";
    status.replaceChildren(
      ...(session.name
        ? [
            feBadge(chapter ? `CHAPTER ${chapter.toUpperCase()}` : "HELPERS", "area"),
            " ",
            isDirty(session) ? feBadge("UNSAVED", "enemy") : feBadge("SAVED", "npc"),
          ]
        : []),
    );
  };

  // ---------- Stage & bytecode ----------

  const goTo = (line: number, col = 1) => {
    if (!editor) return;
    const info = editor.state.doc.line(Math.min(Math.max(line, 1), editor.state.doc.lines));
    editor.dispatch({ selection: { anchor: Math.min(info.from + col - 1, info.to) }, scrollIntoView: true });
    editor.focus();
  };

  /** The dialogue line at or above the cursor, else the first one. */
  const stageIndex = (stage: StageLine[]) => {
    let found = 0;
    stage.forEach((entry, i) => {
      if (entry.line <= cursorLine) found = i;
    });
    return found;
  };

  const renderStage = () => {
    const stage = result?.stage ?? [];
    if (!stage.length) {
      preview.replaceChildren(el("div", { class: "fe-script-note" }, 'No dialogue yet. Type a line such as Seth: "Hello."'));
      return;
    }
    const index = stageIndex(stage);
    const entry = stage[index];
    if (entry.line !== shownLine) {
      shownLine = entry.line;
      page = 0;
    }
    page = Math.min(page, entry.pages.length - 1);
    // The two most recent speakers, in the order they took the stage.
    const cast: StageLine[] = [entry];
    for (let i = index - 1; i >= 0 && cast.length < 2; i--) {
      if (stage[i].speaker.toLowerCase() !== entry.speaker.toLowerCase()) cast.push(stage[i]);
    }
    cast.sort((a, b) => a.line - b.line);
    const portrait = (who: StageLine, side: number) =>
      el(
        "figure",
        { class: `fe-stage-face${who === entry ? " is-speaking" : ""}${side === 0 ? " is-left" : ""}` },
        who.portrait
          ? el("img", { src: assetUrl.portrait(who.portrait), alt: who.speaker, width: "160", height: "144" })
          : el("div", { class: "fe-dialogue__portrait" }, "?"),
        el("figcaption", {}, displayName(who.speaker)),
      );
    const bubble = el(
      "div",
      { class: `fe-dialogue-bubble${cast.indexOf(entry) === 1 ? " is-right" : ""}` },
      el("p", { class: "fe-dialogue__text" }, entry.pages[page], el("span", { class: "fe-dialogue__caret", "aria-hidden": "true" })),
      entry.options ? el("div", { class: "fe-stage-options" }, ...entry.options.map((o) => feBadge(o, "gold"))) : null,
    );
    const step = (delta: number) => {
      if (page + delta >= 0 && page + delta < entry.pages.length) {
        page += delta;
        renderStage();
      } else if (stage[index + delta]) {
        goTo(stage[index + delta].line);
      }
    };
    preview.replaceChildren(
      el(
        "div",
        { class: "fe-dialogue-stage fe-stage" },
        bubble,
        el("div", { class: "fe-dialogue-cast" }, ...cast.map(portrait), cast.length === 1 ? el("span", {}) : null),
      ),
      el(
        "div",
        { class: "showcase-row", style: "justify-content: space-between;" },
        el(
          "span",
          {},
          feBadge(`LINE ${entry.line}`, "flag"),
          " ",
          feBadge(`EMOTE: ${entry.emote.toUpperCase()}`, "saphryn"),
          entry.pages.length > 1 ? ` page ${page + 1}/${entry.pages.length}` : "",
        ),
        el("span", { class: "showcase-row" }, feButton("◀", { variant: "icon", title: "Previous line", onClick: () => step(-1) }), feButton("▶", { variant: "icon", title: "Next line", onClick: () => step(1) })),
      ),
    );
  };

  const renderCode = () => {
    const scripts = result?.scripts ?? [];
    preview.replaceChildren(
      el("div", { class: "fe-script-note" }, "Read-only. Unit group addresses and message ids are placeholders until the build."),
      el(
        "pre",
        { class: "fe-script-code", tabindex: "0" },
        scripts
          .map(
            (s) =>
              `${s.trigger ? `#${s.trigger}@` : "@"}${s.name}\n` +
              s.code.map((c) => `  ${c.offset.toString(16).padStart(4, "0")}  ${c.words.join(" ").padEnd(18)} ${c.text}`).join("\n"),
          )
          .join("\n\n") || "Nothing to compile.",
      ),
    );
  };

  const renderPreview = () => {
    tabs.replaceChildren(
      ...([["stage", "Stage Preview"], ["code", "Compiled Bytecode"]] as const).map(([id, label]) =>
        el(
          "button",
          {
            type: "button",
            class: tab === id ? "fe-tab is-active" : "fe-tab",
            onClick: () => {
              tab = id;
              renderPreview();
            },
          },
          label,
        ),
      ),
    );
    if (tab === "stage") renderStage();
    else renderCode();
  };

  const renderProblems = () => {
    const found = result?.diagnostics ?? [];
    problems.replaceChildren(
      ...(found.length
        ? found.map((d) =>
            el(
              "button",
              { type: "button", class: `fe-script-problem is-${d.severity}`, onClick: () => goTo(d.line, d.col) },
              `${d.severity === "error" ? "✖" : "▲"} ${d.line}:${d.col}  ${d.message}`,
            ),
          )
        : [el("div", { class: "fe-script-note" }, result ? "No problems." : "")]),
    );
  };

  // ---------- Editor ----------

  const lintSource = async (view: EditorView): Promise<Diagnostic[]> => {
    const name = session.name;
    if (!name) return [];
    const source = view.state.doc.toString();
    let next: LintResult;
    try {
      next = await api.lintScript(slug, name, source);
    } catch (error) {
      problems.replaceChildren(el("div", { class: "fe-script-note" }, `Lint unavailable: ${message(error)}`));
      return [];
    }
    if (view !== editor || session.name !== name || view.state.doc.toString() !== source) return [];
    result = next;
    renderProblems();
    renderPreview();
    return next.diagnostics.map((d) => {
      const line = view.state.doc.line(Math.min(d.line, view.state.doc.lines));
      const from = Math.min(line.from + d.col - 1, line.to);
      return { from, to: Math.max(from, Math.min(line.from + d.endCol - 1, line.to)), severity: d.severity, message: d.message };
    });
  };

  const save = async (): Promise<boolean> => {
    const name = session.name;
    if (!name) return false;
    const sent = session.source;
    try {
      await api.putScript(slug, name, sent);
      session.saved = sent;
      if (!list.scripts.some((s) => s.name === name)) list.scripts.push({ name, chapter: chapterOf(name) });
      renderStatus();
      showToast(`Saved ${name}.rpgscript`, "success");
      return true;
    } catch (error) {
      fail(error);
      return false;
    }
  };

  const createState = (source: string) =>
    EditorState.create({
      doc: source,
      extensions: [
        lineNumbers(),
        highlightActiveLine(),
        highlightActiveLineGutter(),
        history(),
        bracketMatching(),
        closeBrackets(),
        highlightSelectionMatches(),
        indentUnit.of("  "),
        rpgscript,
        autocompletion({ override: [rpgscriptCompletion(() => catalog)] }),
        rpgscriptHover(() => catalog),
        linter(lintSource, { delay: 300 }),
        lintGutter(),
        keymap.of([
          { key: "Mod-s", preventDefault: true, run: () => (void save(), true) },
          ...closeBracketsKeymap,
          ...completionKeymap,
          ...defaultKeymap,
          ...historyKeymap,
          ...searchKeymap,
          ...lintKeymap,
          indentWithTab,
        ]),
        EditorState.readOnly.of(session.name === null),
        EditorView.updateListener.of((update) => {
          if (update.docChanged) {
            session.source = update.state.doc.toString();
            renderStatus();
          }
          if (update.docChanged || update.selectionSet) {
            const line = update.state.doc.lineAt(update.state.selection.main.head).number;
            if (line !== cursorLine) {
              cursorLine = line;
              if (tab === "stage") renderStage();
            }
          }
        }),
      ],
    });

  const loadCatalog = () => {
    const name = session.name;
    api.scriptCatalog(slug, name).then((next) => {
      if (name === session.name) catalog = next;
    }, fail);
  };

  /** Show the session's script in a fresh editor state (no undo across files). */
  const show = () => {
    result = null;
    cursorLine = 1;
    shownLine = -1;
    editor?.setState(createState(session.source));
    renderStatus();
    renderProblems();
    renderPreview();
    loadCatalog();
  };

  const open = (name: string, source: string, saved: string) => {
    Object.assign(session, { name, source, saved });
    window.localStorage.setItem(lastKey(slug), name);
    show();
  };

  const discardThen = (go: () => void) => {
    if (!isDirty(session)) go();
    else showConfirmModal("Discard Unsaved Changes?", [el("p", {}, `${session.name}.rpgscript has unsaved edits.`)], { onOkay: go });
  };

  const load = (name: string) => {
    if (name === session.name) return;
    discardThen(() => {
      api.getScript(slug, name).then((doc) => open(name, doc.source, doc.source), fail);
    });
  };

  const openLoadModal = () => {
    const names = new Set(list.scripts.map((s) => s.name));
    const stored = folders.filter((n) => n.kind === "folder" || names.has(n.id));
    const nodes: AssetTreeNode[] = [
      ...stored.map((n) => ({ ...n, fixedName: n.kind === "asset" })),
      ...[...names]
        .filter((id) => !stored.some((n) => n.id === id))
        .map((id): AssetTreeNode => ({ id, name: id, kind: "asset", parentId: null, fixedName: true })),
    ];
    for (const node of nodes) node.badge = chapterOf(node.id)?.toUpperCase();
    let picked: string | null = session.name;
    const tree = feAssetTree({
      nodes,
      selectedId: picked,
      assetLabel: "scripts",
      onSelect: (node) => (picked = node?.kind === "asset" ? node.id : null),
      onDoubleClickAsset: (node) => {
        close();
        load(node.id);
      },
      onChange: (next) => {
        folders = next.map(({ id, name, kind, parentId }) => ({ id, name, kind, parentId }));
        const scripts = folders;
        folderSaves = folderSaves.then(() => api.putFolders(slug, { scripts })).catch(fail);
      },
    });
    const close = showConfirmModal("Load Script", [tree], {
      onOkay: () => {
        if (picked) load(picked);
      },
    });
  };

  const newScript = () => {
    const missing = list.chapters.find((c) => !list.scripts.some((s) => s.name === c.script));
    const input = el("input", { class: "fe-input", maxlength: "64" });
    input.value = missing?.script ?? "";
    showConfirmModal(
      "New Script",
      [
        el("p", {}, "File name (a-z, 0-9, - and _). A chapter id makes it that chapter's script; any other name holds helpers."),
        input,
      ],
      {
        onOkay: () => {
          const name = input.value.trim().toLowerCase();
          if (!/^[a-z0-9][a-z0-9_-]{0,63}$/.test(name) || name === "lint" || name === "catalog") {
            showToast("Invalid script name", "danger");
          } else if (list.scripts.some((s) => s.name === name)) {
            load(name);
          } else {
            discardThen(() => {
              open(name, template(name, chapterOf(name)), "");
              void save().then(loadCatalog);
            });
          }
        },
      },
    );
    input.focus();
  };

  const remove = () => {
    const name = session.name;
    if (!name) return;
    showConfirmModal("Delete Script?", [el("p", {}, `Delete ${name}.rpgscript from this project?`)], {
      onOkay: () => {
        api.deleteScript(slug, name).then(async () => {
          list.scripts = list.scripts.filter((s) => s.name !== name);
          const next = list.scripts[0]?.name;
          const source = next ? (await api.getScript(slug, next)).source : "";
          Object.assign(session, { name: next ?? null, source, saved: source });
          show();
        }).catch(fail);
      },
    });
  };

  root.replaceChildren(
    el(
      "div",
      { class: "fe-cutscene" },
      feWindow("RPGScript", [
        el(
          "div",
          { class: "showcase-row", style: "gap: 8px; margin-bottom: 8px;" },
          feButton("Load Script...", { variant: "primary", onClick: openLoadModal }),
          feButton("+ New Script", { variant: "gold", onClick: newScript }),
          feButton("Save", { variant: "success", title: "Ctrl+S", onClick: () => void save() }),
          feButton("Delete", { variant: "danger", onClick: remove }),
          title,
          status,
        ),
        editorHost,
        problems,
      ]),
      feWindow("Sacred Stones Stage", [tabs, preview]),
    ),
  );
  editor = new EditorView({ parent: editorHost });
  activeSave = () => (session.name ? save() : null);
  show();
}
