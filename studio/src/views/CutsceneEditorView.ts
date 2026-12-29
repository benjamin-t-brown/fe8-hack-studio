/**
 * Cutscene Editor: the project's scripts/*.rpgscript files in CodeMirror 6, linted and
 * compiled by the server (tools/rpgscript_fe8.py), with a Sacred Stones stage that
 * follows the cursor line. Edits are a draft until saved (Ctrl+S).
 */
import { acceptCompletion, autocompletion, closeBrackets, closeBracketsKeymap, completionKeymap } from "@codemirror/autocomplete";
import { defaultKeymap, history, historyKeymap, indentWithTab } from "@codemirror/commands";
import { bracketMatching, indentUnit } from "@codemirror/language";
import { Diagnostic, linter, lintGutter, lintKeymap } from "@codemirror/lint";
import { highlightSelectionMatches, searchKeymap } from "@codemirror/search";
import { EditorState } from "@codemirror/state";
import { EditorView, highlightActiveLine, highlightActiveLineGutter, keymap, lineNumbers } from "@codemirror/view";
import { api, assetUrl, Catalog, FolderNode, LintResult, ScriptCatalog, ScriptList, StageLine, StagePortrait, UnitsFile } from "../api";
import { drawMetatile, loadImage } from "../components/MapCanvas";
import { AssetTreeNode, el, feAssetTree, feBadge, feButton, feWindow, showConfirmModal, showIconPickerModal, showToast } from "../ui/components";
import { loadViewState, saveViewState } from "../ui/persist";
import { displayName, rpgscript, rpgscriptCompletion, rpgscriptHover } from "./rpgscriptLanguage";

interface ScriptBuffer {
  name: string;
  source: string;
  saved: string;
}

interface Session {
  name: string | null;
  source: string;
  saved: string;
  tabs: string[];
  buffers: Map<string, ScriptBuffer>;
}

const sessions = new Map<string, Session>();
let editor: EditorView | null = null;
let activeSave: (() => Promise<boolean> | null) | null = null;

const bufDirty = (b: ScriptBuffer) => b.source !== b.saved;
const isDirty = (s: Session) =>
  (s.name !== null && s.source !== s.saved) || [...s.buffers.values()].some(bufDirty);

const syncActiveBuffer = (s: Session) => {
  if (!s.name) return;
  const buf = s.buffers.get(s.name);
  if (buf) {
    buf.source = s.source;
    buf.saved = s.saved;
  } else {
    s.buffers.set(s.name, { name: s.name, source: s.source, saved: s.saved });
  }
};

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

/** Save this project's unsaved scripts, whichever view is showing. */
export async function savePendingScript(slug: string): Promise<void> {
  const session = sessions.get(slug);
  if (!session) return;
  syncActiveBuffer(session);
  for (const buf of session.buffers.values()) {
    if (!bufDirty(buf)) continue;
    const sent = buf.source;
    await api.putScript(slug, buf.name, sent);
    buf.saved = sent;
    if (session.name === buf.name) session.saved = sent;
  }
}

/** The script file open in the editor. */
export function openScriptName(slug: string): string | null {
  return sessions.get(slug)?.name ?? null;
}

/** Pre-select a script file before switching to the Cutscene Editor (e.g. from Map Editor triggers). */
export function selectScript(slug: string, scriptFile: string): void {
  const clean = scriptFile.replace(/\.rpgscript$/i, "");
  const session = sessions.get(slug);
  if (session) {
    session.name = clean;
    if (!session.tabs.includes(clean)) session.tabs.push(clean);
  }
  const persisted = loadViewState(slug, "cutscene", { tabs: [] as string[], active: null as string | null });
  const tabs = persisted.tabs.includes(clean) ? persisted.tabs : [...persisted.tabs, clean];
  saveViewState(slug, "cutscene", { tabs, active: clean });
  window.localStorage.setItem(lastKey(slug), clean);
}

const message = (error: unknown) => (error instanceof Error ? error.message : String(error));
const fail = (error: unknown) => showToast(message(error), "danger");

/**
 * Port of regem-ludos/rpgscript-format (`RPGScriptFormatter`).
 * Strips trailing semicolons, resets indent on `#`/`@` headers (then indents
 * the body by 2 spaces), and adjusts indent on `{` / `}` blocks.
 */
function formatRpgScript(source: string): string {
  const lines = source.replace(/\r\n?/g, "\n").split("\n");
  let indentLevel = 0;
  const out = lines.map((text) => {
    let trimmed = text.trim();
    while (trimmed.slice(-1) === ";") {
      trimmed = trimmed.slice(0, -1);
    }
    const trimmedNoComments = trimmed.replace(/\/\*[\s\S]*?\*\/|([^:]|^)\/\/.*$/gm, "").trim();
    if (trimmedNoComments === "") {
      return text.replace(/^(\s*)(.*)$/, (_, lead: string, rest: string) => lead + rest.replace(/ {2,}/g, " "));
    }
    trimmed = trimmed.replace(/ {2,}/g, " ");

    let incIndent = false;
    if (trimmedNoComments.charAt(0) === "@" || trimmedNoComments.charAt(0) === "#") {
      indentLevel = 0;
      incIndent = true;
    }
    if (trimmedNoComments === "}") {
      indentLevel = Math.max(0, indentLevel - 1);
    }

    const formatted = `${"  ".repeat(indentLevel)}${trimmed}`;

    if (incIndent) {
      indentLevel++;
    } else if (trimmed.slice(-1) === "{") {
      indentLevel++;
    }
    return formatted;
  });
  return out.join("\n");
}
const lastKey = (slug: string) => `fe-studio-script:${slug}`;

function template(name: string, chapter: string | null): string {
  if (!chapter) return `// Helper script: run it with +:${name}()\n@${name}\n  \n`;
  return `// Scene script for ${chapter}. #load@ replaces the chapter's opening script.\n#load@opening\n@this\n  +loadUnits(player)\n  \n`;
}

export function renderCutsceneEditor(slug: string | null, ready: Promise<unknown>): HTMLElement {
  editor?.destroy();
  editor = null;
  activeSave = null;
  const root = el("div", {}, feWindow("Script Editor", [el("div", {}, slug ? "Loading…" : "Open a project in Project Select first.")]));
  if (!slug) return root;
  void (async () => {
    await ready;
    const [list, folders] = await Promise.all([api.listScripts(slug), api.getFolders(slug)]);
    let session = sessions.get(slug);
    if (!session) {
      const persisted = loadViewState(slug, "cutscene", {
        tabs: [] as string[],
        active: window.localStorage.getItem(lastKey(slug)) as string | null,
      });
      const existingNames = new Set(list.scripts.map((s) => s.name));
      const validTabs = persisted.tabs.filter((t) => existingNames.has(t));
      const activeName =
        (persisted.active && existingNames.has(persisted.active) ? persisted.active : null) ??
        validTabs[0] ??
        list.scripts[0]?.name ??
        null;
      if (activeName && !validTabs.includes(activeName)) validTabs.push(activeName);
      session = { name: activeName, source: "", saved: "", tabs: validTabs, buffers: new Map() };
      sessions.set(slug, session);
    }
    if (session.name && !session.buffers.has(session.name)) {
      const source = (await api.getScript(slug, session.name)).source;
      session.source = source;
      session.saved = source;
      session.buffers.set(session.name, { name: session.name, source, saved: source });
    } else if (session.name) {
      const buf = session.buffers.get(session.name)!;
      session.source = buf.source;
      session.saved = buf.saved;
    }
    if (!root.isConnected) return; // the user switched tabs while this was loading
    mount(root, slug, session, list, folders.scripts ?? []);
  })().catch((error) => {
    root.replaceChildren(feWindow("Script Editor", [el("div", {}, `Could not load scripts: ${message(error)}`)]));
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
  let playing = false;
  let playIdx = 0;
  let playStage: StageLine[] = [];
  let stepStage: StageLine[] = [];
  let stepIdx = 0;
  let suppressCursorSync = false;
  let playTimer: number | null = null;
  let typeTimer: number | null = null;
  let typeDone = true;
  let fullText = "";
  let textEl: HTMLElement | null = null;
  let prevCastKeys = new Set<string>();
  let fadeBlack = false;

  // Optional chapter map backdrop (loaded lazily when editing a chapter script)
  interface BackdropData {
    chapterId: string;
    width: number;
    height: number;
    rows: string[];
    legend: Record<string, number>;
    tilesetImg: HTMLImageElement;
    placements: Record<string, Array<{ unit: string; x: number; y: number }>>;
    units: UnitsFile["units"];
    catalog: Catalog;
    spriteImgs: Map<string, HTMLImageElement>;
  }
  let backdrop: BackdropData | null = null;
  let backdropChapterLoaded: string | null = null;

  const stopPlayback = () => {
    playing = false;
    if (playTimer !== null) {
      window.clearTimeout(playTimer);
      playTimer = null;
    }
    if (typeTimer !== null) {
      window.clearInterval(typeTimer);
      typeTimer = null;
    }
    typeDone = true;
  };

  const loadBackdrop = async () => {
    const chId = chapterOf(session.name);
    if (!chId || chId === backdropChapterLoaded) return;
    backdropChapterLoaded = chId;
    try {
      const [ch, unitsFile, projCatalog, tilesets] = await Promise.all([
        api.getDocument<Record<string, unknown>>(slug, "chapters", chId),
        api.getUnits(slug),
        api.getCatalog(slug),
        api.getProjectTilesets(slug),
      ]);
      const mapRef = ch.map;
      const mapDoc =
        typeof mapRef === "string"
          ? await api.getDocument<Record<string, unknown>>(slug, "maps", mapRef)
          : (mapRef as Record<string, unknown> | undefined);
      if (!mapDoc || !Array.isArray(mapDoc.rows) || !mapDoc.legend) return;
      const tsSpec = mapDoc.tileset as { obj1?: number; palette?: number; config?: number } | undefined;
      const tsEntry = tilesets.find(
        (t) => tsSpec && t.obj1 === tsSpec.obj1 && t.palette === tsSpec.palette && t.config === tsSpec.config,
      ) ?? tilesets[0];
      const tilesetImg = await loadImage(assetUrl.tileset(tsEntry?.id ?? 1, slug));
      const placements: Record<string, Array<{ unit: string; x: number; y: number }>> = {};
      const chUnits = ch.units as { player?: Array<{ unit: string; x: number; y: number }> } | undefined;
      if (Array.isArray(chUnits?.player)) placements.player = chUnits.player;
      const waves = ch.waves as Record<string, Array<{ unit: string; x: number; y: number }>> | undefined;
      if (waves && typeof waves === "object") {
        for (const [k, v] of Object.entries(waves)) if (Array.isArray(v)) placements[k] = v;
      }
      backdrop = {
        chapterId: chId,
        width: Number(mapDoc.width) || (mapDoc.rows as string[]).length,
        height: Number(mapDoc.height) || (mapDoc.rows as string[]).length,
        rows: mapDoc.rows as string[],
        legend: mapDoc.legend as Record<string, number>,
        tilesetImg,
        placements,
        units: unitsFile.units,
        catalog: projCatalog,
        spriteImgs: new Map(),
      };
      if (root.isConnected && tab === "stage" && !playing) renderStage();
    } catch {
      // Chapter may be cutscene-only or have no map; keep dark navy backdrop.
    }
  };

  const drawBackdropCanvas = (stage: StageLine[], upToIndex: number): HTMLCanvasElement | null => {
    if (!backdrop) return null;
    const b = backdrop;
    // Replay map state (loaded waves, moved units, camera) up to upToIndex
    const activeUnits = new Map<string, { x: number; y: number; faction: "player" | "enemy" }>();
    let camX = Math.floor(b.width / 2);
    let camY = Math.floor(b.height / 2);
    let loadedAny = false;
    for (let i = 0; i <= upToIndex && i < stage.length; i++) {
      const ev = stage[i].event;
      if (!ev) continue;
      if (ev.kind === "loadUnits" && ev.wave && b.placements[ev.wave]) {
        loadedAny = true;
        for (const p of b.placements[ev.wave]) {
          const u = Object.entries(b.units).find(([k]) => k.toLowerCase() === p.unit.toLowerCase())?.[1];
          const f = (p as { faction?: string }).faction ?? u?.faction ?? (ev.wave === "player" ? "player" : "enemy");
          activeUnits.set(p.unit.toLowerCase(), { x: p.x, y: p.y, faction: f === "player" ? "player" : "enemy" });
        }
      } else if (ev.kind === "moveUnit" && ev.unit && ev.x !== undefined && ev.y !== undefined) {
        const cur = activeUnits.get(ev.unit.toLowerCase());
        if (cur) activeUnits.set(ev.unit.toLowerCase(), { ...cur, x: ev.x, y: ev.y });
      } else if (ev.kind === "camera") {
        if (ev.x !== undefined && ev.y !== undefined) {
          camX = ev.x;
          camY = ev.y;
        } else if (ev.unit) {
          const cur = activeUnits.get(ev.unit.toLowerCase());
          if (cur) {
            camX = cur.x;
            camY = cur.y;
          }
        }
      }
    }
    if (!loadedAny && b.placements.player) {
      for (const p of b.placements.player) activeUnits.set(p.unit.toLowerCase(), { x: p.x, y: p.y, faction: "player" });
    }

    const viewCols = Math.min(b.width, 15);
    const viewRows = Math.min(b.height, 10);
    const startX = Math.max(0, Math.min(b.width - viewCols, camX - Math.floor(viewCols / 2)));
    const startY = Math.max(0, Math.min(b.height - viewRows, camY - Math.floor(viewRows / 2)));
    const canvas = el("canvas", {
      class: "fe-stage-backdrop",
      width: String(viewCols * 16),
      height: String(viewRows * 16),
    }) as HTMLCanvasElement;
    const ctx = canvas.getContext("2d")!;
    ctx.imageSmoothingEnabled = false;
    for (let y = 0; y < viewRows; y++) {
      const row = b.rows[startY + y] ?? "";
      for (let x = 0; x < viewCols; x++) {
        const tileVal = b.legend[row[x]] ?? 0;
        drawMetatile(ctx, b.tilesetImg, tileVal, x * 16, y * 16, 16);
      }
    }
    for (const [unitKey, pos] of activeUnits) {
      const u = Object.entries(b.units).find(([k]) => k.toLowerCase() === unitKey)?.[1];
      if (!u) continue;
      const cls = b.catalog.classes.find((c) => c.id === u.class);
      if (!cls || cls.spriteId === undefined) continue;
      const sprKey = `${cls.spriteId}:${pos.faction}`;
      let spr = b.spriteImgs.get(sprKey);
      if (!spr) {
        spr = new Image();
        spr.src = assetUrl.mapSprite(cls.spriteId, pos.faction, slug);
        b.spriteImgs.set(sprKey, spr);
      }
      if (spr.complete && spr.naturalWidth > 0) {
        const dx = (pos.x - startX) * 16 + Math.floor((16 - spr.naturalWidth) / 2);
        const dy = (pos.y - startY) * 16 + (16 - spr.naturalHeight);
        ctx.drawImage(spr, dx, dy);
      }
    }
    return canvas;
  };

  const title = el("strong", {});
  const status = el("span", {});
  const problems = el("div", { class: "fe-script-problems" });
  const problemsBar = el("div", { class: "showcase-row", style: "gap: 6px; margin-top: 8px; align-items: center;" });
  const problemFilters = loadViewState(slug, "cutscene-filters", {
    error: true,
    warning: true,
    info: true,
  });
  const preview = el("div", { class: "showcase-col" });
  const tabs = el("div", { class: "fe-tabs" });
  const editorHost = el("div", { class: "fe-script-editor" });
  const scriptTabsHost = el("div", { class: "fe-tabs", style: "margin-bottom: 6px; flex-wrap: wrap;" });
  const treeHost = el("div", { class: "showcase-col", style: "gap: 8px;" });

  const persistTabs = () => saveViewState(slug, "cutscene", { tabs: session.tabs, active: session.name });

  const formatCurrent = () => {
    if (!editor || !session.name) return;
    const current = editor.state.doc.toString();
    const formatted = formatRpgScript(current);
    if (formatted === current) {
      showToast("Already formatted");
      return;
    }
    editor.dispatch({ changes: { from: 0, to: current.length, insert: formatted } });
    showToast("Formatted script", "success");
  };

  const chapterOf = (name: string | null) => list.chapters.find((c) => c.script === name)?.id ?? null;
  const chapterTitleOf = (name: string | null) => {
    const ch = list.chapters.find((c) => c.script === name);
    return ch ? (ch.title || ch.id) : null;
  };

  const renderStatus = () => {
    const chapterTitle = chapterTitleOf(session.name);
    title.textContent = session.name ? `${session.name}.rpgscript` : "No script loaded";
    status.replaceChildren(
      ...(session.name
        ? [
            feBadge(chapterTitle ? chapterTitle : "HELPERS", "area"),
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

  const SLOT_POS: Record<string, { left: string; side: "left" | "right"; offscreen?: boolean }> = {
    farFarLeft: { left: "4%", side: "left", offscreen: true },
    farLeft: { left: "12%", side: "left" },
    midLeft: { left: "24%", side: "left" },
    left: { left: "36%", side: "left" },
    right: { left: "64%", side: "right" },
    midRight: { left: "76%", side: "right" },
    farRight: { left: "88%", side: "right" },
    farFarRight: { left: "96%", side: "right", offscreen: true },
  };

  /** Find the script containing `cursorLine` (for call-stack-ordered playback). */
  const activeScriptStage = (): StageLine[] => {
    const scripts = result?.scripts ?? [];
    let picked = scripts[0];
    for (const s of scripts) {
      if (s.line <= cursorLine) picked = s;
    }
    return picked?.stage?.length ? picked.stage : (result?.stage ?? []);
  };

  const renderStage = (animateStep = false) => {
    const activeStack = playing && playStage.length ? playStage : stepStage.length ? stepStage : null;
    const stage = activeStack ?? (result?.stage ?? []);
    if (!stage.length) {
      stopPlayback();
      stepStage = [];
      preview.replaceChildren(
        el("div", { class: "fe-script-note" }, 'No dialogue yet. Type a line such as Seth: "Hello." or +showPortrait(Seth, farLeft)'),
      );
      return;
    }
    const index = playing
      ? Math.min(playIdx, stage.length - 1)
      : stepStage.length
        ? Math.min(stepIdx, stage.length - 1)
        : stageIndex(stage);
    const entry = stage[index];
    if (entry.line !== shownLine) {
      shownLine = entry.line;
      page = 0;
    }
    page = entry.pages.length ? Math.min(page, entry.pages.length - 1) : 0;

    // Determine black fade curtain & active conversation background up to index
    fadeBlack = false;
    let activeBg: number | null = null;
    for (let i = 0; i <= index; i++) {
      const ev = stage[i].event;
      if (ev?.kind === "fadeOut") fadeBlack = true;
      else if (ev?.kind === "fadeIn") fadeBlack = false;
      else if (ev?.kind === "setBackground" && ev.bg !== undefined) activeBg = ev.bg;
      else if (ev?.kind === "clearBackground") activeBg = null;
    }

    const cast: StagePortrait[] = entry.cast ?? [];
    const speakerName = entry.speaker?.toLowerCase() ?? null;
    const speaking = speakerName ? cast.find((c) => c.speaker.toLowerCase() === speakerName) : null;
    const speakingPos = speaking ? SLOT_POS[speaking.slot] : undefined;
    const speakingRight = speakingPos?.side === "right";
    const tailX = speakingPos ? speakingPos.left : speakingRight ? "76%" : "24%";

    const nextCastKeys = new Set<string>();
    const enteringEls: HTMLElement[] = [];
    const portrait = (who: StagePortrait) => {
      const pos = SLOT_POS[who.slot] ?? SLOT_POS.midLeft;
      const isSpeaking = !speakerName || who.speaker.toLowerCase() === speakerName;
      const key = `${who.speaker.toLowerCase()}:${who.portrait ?? 0}`;
      nextCastKeys.add(key);
      const isNew = animateStep && !prevCastKeys.has(key);
      const fig = el(
        "figure",
        {
          class: `fe-stage-face${isSpeaking ? " is-speaking" : ""}${pos.side === "left" ? " is-left" : ""}${pos.offscreen ? " is-offscreen" : ""}${isNew ? " is-entering" : ""}`,
          style: `left: ${pos.left};`,
        },
        who.portrait
          ? el("img", { src: assetUrl.portrait(who.portrait, slug), alt: who.speaker, width: "120", height: "108" })
          : el("div", { class: "fe-dialogue__portrait" }, "?"),
        el("figcaption", {}, displayName(who.speaker), el("span", { class: "fe-stage-slot" }, who.slot)),
      );
      if (isNew) enteringEls.push(fig);
      return fig;
    };

    if (typeTimer !== null) {
      window.clearInterval(typeTimer);
      typeTimer = null;
    }
    fullText = entry.pages[page] ?? "";
    const textSpan = el("span", {}, animateStep && entry.speaker ? "" : fullText);
    textEl = textSpan;
    typeDone = !(animateStep && entry.speaker && fullText.length > 0);

    const bubble = entry.speaker
      ? el(
          "div",
          { class: `fe-dialogue-bubble${speakingRight ? " is-right" : ""}`, style: `--tail-x: ${tailX};` },
          el("p", { class: "fe-dialogue__text" }, textSpan, el("span", { class: "fe-dialogue__caret", "aria-hidden": "true" })),
          entry.options ? el("div", { class: "fe-stage-options" }, ...entry.options.map((o) => feBadge(o, "gold"))) : null,
        )
      : playing
        ? el("div", { style: "min-height: 62px; margin-bottom: 14px;" })
        : el("div", { class: "fe-stage-action" }, entry.action ?? "Stage");

    const step = (delta: number) => {
      stopPlayback();
      if (entry.pages.length && page + delta >= 0 && page + delta < entry.pages.length) {
        page += delta;
        renderStage(false);
        return;
      }
      if (stage[index + delta]) {
        if (stepStage.length) stepIdx = index + delta;
        playIdx = index + delta;
        suppressCursorSync = true;
        goTo(stage[index + delta].line);
        suppressCursorSync = false;
        renderStage(false);
      }
    };

    const stepInto = () => {
      stopPlayback();
      const targetStage = stepStage.length ? stepStage : activeScriptStage();
      if (!targetStage.length) return;
      if (!stepStage.length) {
        stepStage = targetStage;
        const pos = targetStage.findIndex((s) => s.line === entry.line);
        stepIdx = pos >= 0 ? pos : 0;
      }
      if (entry.pages.length && page + 1 < entry.pages.length) {
        page++;
        renderStage(false);
        return;
      }
      if (stepIdx + 1 < stepStage.length) {
        stepIdx++;
        page = 0;
        suppressCursorSync = true;
        goTo(stepStage[stepIdx].line);
        suppressCursorSync = false;
        renderStage(false);
      }
    };

    const advancePlay = () => {
      if (!playing || !root.isConnected) return;
      const curStage = playStage.length ? playStage : (result?.stage ?? []);
      const cur = curStage[playIdx];
      if (!cur) {
        stopPlayback();
        renderStage(false);
        return;
      }
      if (cur.pages.length && page + 1 < cur.pages.length) {
        page++;
        renderStage(true);
        return;
      }
      if (playIdx + 1 < curStage.length) {
        playIdx++;
        page = 0;
        goTo(curStage[playIdx].line);
        renderStage(true);
      } else {
        stopPlayback();
        renderStage(false);
      }
    };

    const startPlay = (fromStart = false) => {
      stopPlayback();
      const targetStage = activeScriptStage();
      if (!targetStage.length) return;
      playStage = targetStage;
      playing = true;
      if (fromStart) {
        playIdx = 0;
      } else {
        const curPos = targetStage.findIndex((s) => s.line === entry.line);
        playIdx = curPos >= 0 && curPos < targetStage.length - 1 ? curPos : 0;
      }
      page = 0;
      prevCastKeys = new Set();
      goTo(playStage[playIdx].line);
      renderStage(true);
    };

    const bgNode =
      activeBg !== null
        ? el("img", {
            class: "fe-stage-backdrop",
            src: assetUrl.background(activeBg),
            alt: `Background #${activeBg}`,
            style: "opacity: 1;",
          })
        : drawBackdropCanvas(stage, index);
    const fadeCurtain = el("div", {
      class: "fe-stage-fade",
      style: `opacity: ${fadeBlack ? 1 : 0};`,
    });

    const stageBox = el(
      "div",
      {
        class: "fe-dialogue-stage fe-stage",
        title: playing ? "Click to advance / skip typing" : "Click to play from here",
        onClick: () => {
          if (!playing) return;
          if (!typeDone && textEl) {
            if (typeTimer !== null) {
              window.clearInterval(typeTimer);
              typeTimer = null;
            }
            textEl.textContent = fullText;
            typeDone = true;
            if (playTimer !== null) window.clearTimeout(playTimer);
            playTimer = window.setTimeout(advancePlay, 700);
          } else {
            if (playTimer !== null) window.clearTimeout(playTimer);
            advancePlay();
          }
        },
      },
      bgNode,
      bubble,
      el(
        "div",
        { class: "fe-dialogue-cast fe-stage-cast" },
        ...(cast.length ? cast.map(portrait) : [el("div", { class: "fe-stage-empty" }, bgNode ? "" : "No portraits on screen")]),
      ),
      fadeCurtain,
    );

    prevCastKeys = nextCastKeys;
    if (enteringEls.length) {
      window.requestAnimationFrame(() => {
        for (const fig of enteringEls) fig.classList.remove("is-entering");
      });
    }

    preview.replaceChildren(
      stageBox,
      el(
        "div",
        { class: "showcase-row", style: "justify-content: space-between; flex-wrap: wrap;" },
        el(
          "span",
          {},
          feBadge(`LINE ${entry.line}`, "flag"),
          " ",
          entry.speaker
            ? feBadge(`EMOTE: ${entry.emote.toUpperCase()}`, "saphryn")
            : feBadge((entry.event?.kind ?? "ACTION").toUpperCase(), "area"),
          entry.pages.length > 1 ? ` page ${page + 1}/${entry.pages.length}` : "",
        ),
        el(
          "span",
          { class: "showcase-row", style: "gap: 4px;" },
          feButton(playing ? "⏸ Pause" : "▶ Play", {
            variant: playing ? "danger" : "gold",
            onClick: () => {
              if (playing) {
                stopPlayback();
                renderStage(false);
              } else {
                startPlay(false);
              }
            },
          }),
          feButton("⏮ Restart", {
            onClick: () => startPlay(true),
          }),
          feButton("◀", { variant: "icon", title: "Previous line", onClick: () => step(-1) }),
          feButton("▶", { variant: "icon", title: "Next line", onClick: () => step(1) }),
          feButton("⤵ Into", { title: "Step into +:helper() call (execution order)", onClick: stepInto }),
        ),
      ),
    );

    // Schedule auto-advance & typewriter when playing
    if (playing && animateStep) {
      if (playTimer !== null) window.clearTimeout(playTimer);
      if (entry.speaker && fullText.length > 0) {
        let pos = 0;
        typeTimer = window.setInterval(() => {
          if (!root.isConnected || !playing) return stopPlayback();
          pos += 1;
          if (textEl) textEl.textContent = fullText.slice(0, pos);
          if (pos >= fullText.length) {
            if (typeTimer !== null) {
              window.clearInterval(typeTimer);
              typeTimer = null;
            }
            typeDone = true;
            const readMs = Math.min(2400, 900 + fullText.length * 15);
            playTimer = window.setTimeout(advancePlay, readMs);
          }
        }, 18);
      } else {
        const ev = entry.event;
        const waitMs = ev?.immediate
          ? 16
          : ev?.kind === "wait"
            ? Math.min(4000, Math.max(80, ev.ms ?? 267))
            : ev?.kind === "fadeIn" || ev?.kind === "fadeOut"
              ? Math.max(200, Math.round((16 / Math.max(1, ev.speed ?? 16)) * 360))
              : ev?.kind === "moveUnit" || ev?.kind === "loadUnits" || ev?.kind === "camera"
                ? 480
                : 267;
        playTimer = window.setTimeout(advancePlay, waitMs);
      }
    }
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
    const all = result?.diagnostics ?? [];
    const counts = {
      error: all.filter((d) => d.severity === "error").length,
      warning: all.filter((d) => d.severity === "warning").length,
      info: all.filter((d) => d.severity === "info").length,
    };
    const toggle = (sev: "error" | "warning" | "info") => {
      problemFilters[sev] = !problemFilters[sev];
      saveViewState(slug, "cutscene-filters", problemFilters);
      renderProblems();
    };
    problemsBar.replaceChildren(
      el("span", { class: "fe-script-note" }, "Problems:"),
      feButton(`✖ Errors (${counts.error})`, {
        variant: "danger",
        active: problemFilters.error,
        onClick: () => toggle("error"),
      }),
      feButton(`▲ Warnings (${counts.warning})`, {
        variant: "gold",
        active: problemFilters.warning,
        onClick: () => toggle("warning"),
      }),
      feButton(`● Notices (${counts.info})`, {
        variant: "success",
        active: problemFilters.info,
        onClick: () => toggle("info"),
      }),
    );

    const found = all.filter((d) => problemFilters[d.severity]);
    problems.replaceChildren(
      ...(found.length
        ? found.map((d) =>
            el(
              "button",
              { type: "button", class: `fe-script-problem is-${d.severity}`, onClick: () => goTo(d.line, d.col) },
              `${d.severity === "error" ? "✖" : d.severity === "warning" ? "▲" : "●"} ${d.line}:${d.col}  ${d.message}`,
            ),
          )
        : [el("div", { class: "fe-script-note" }, result ? (all.length ? "All messages filtered out." : "No problems.") : "")]),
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
      syncActiveBuffer(session);
      if (!list.scripts.some((s) => s.name === name)) list.scripts.push({ name, chapter: chapterOf(name) });
      renderStatus();
      renderScriptTabs();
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
        autocompletion({ override: [rpgscriptCompletion(() => catalog, slug)] }),
        rpgscriptHover(() => catalog, slug),
        linter(lintSource, { delay: 300 }),
        lintGutter(),
        keymap.of([
          { key: "Mod-s", preventDefault: true, run: () => (void save(), true) },
          { key: "Shift-Alt-f", preventDefault: true, run: () => (formatCurrent(), true) },
          ...closeBracketsKeymap,
          ...completionKeymap,
          ...defaultKeymap,
          ...historyKeymap,
          ...searchKeymap,
          ...lintKeymap,
          { key: "Tab", run: acceptCompletion },
          indentWithTab,
        ]),
        EditorState.readOnly.of(session.name === null),
        EditorView.updateListener.of((update) => {
          if (update.docChanged) {
            session.source = update.state.doc.toString();
            syncActiveBuffer(session);
            renderStatus();
            renderScriptTabs();
          }
          if (update.docChanged || update.selectionSet) {
            const line = update.state.doc.lineAt(update.state.selection.main.head).number;
            if (line !== cursorLine) {
              cursorLine = line;
              if (!suppressCursorSync) stepStage = [];
              if (tab === "stage" && !playing && !suppressCursorSync) renderStage();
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

  const renderScriptTabs = () => {
    if (!session.tabs.length) {
      scriptTabsHost.replaceChildren(el("div", { class: "fe-script-note" }, "No open scripts"));
      return;
    }
    scriptTabsHost.replaceChildren(
      ...session.tabs.map((name) => {
        const buf = session.buffers.get(name);
        const dirty = buf ? bufDirty(buf) : name === session.name && session.source !== session.saved;
        const closeBtn = el(
          "span",
          {
            title: `Close ${name}.rpgscript`,
            style: "margin-left: 6px; opacity: 0.7; padding: 0 2px;",
            onClick: (e: Event) => {
              e.stopPropagation();
              closeTab(name);
            },
          },
          "×",
        );
        return el(
          "button",
          {
            type: "button",
            class: name === session.name ? "fe-tab is-active" : "fe-tab",
            onClick: () => load(name),
          },
          `${name}${dirty ? " •" : ""}`,
          closeBtn,
        );
      }),
    );
  };

  const closeTab = (name: string) => {
    syncActiveBuffer(session);
    const buf = session.buffers.get(name);
    const doClose = () => {
      session.buffers.delete(name);
      const idx = session.tabs.indexOf(name);
      session.tabs = session.tabs.filter((t) => t !== name);
      if (session.name === name) {
        const nextName = session.tabs[Math.min(idx, session.tabs.length - 1)] ?? null;
        if (nextName) {
          void activateTab(nextName);
        } else {
          Object.assign(session, { name: null, source: "", saved: "" });
          persistTabs();
          show();
        }
      } else {
        persistTabs();
        renderScriptTabs();
      }
    };
    if (buf && bufDirty(buf)) {
      showConfirmModal("Discard Unsaved Changes?", [el("p", {}, `${name}.rpgscript has unsaved edits.`)], { onOkay: doClose });
    } else {
      doClose();
    }
  };

  const activateTab = async (name: string) => {
    syncActiveBuffer(session);
    if (!session.tabs.includes(name)) session.tabs.push(name);
    let buf = session.buffers.get(name);
    if (!buf) {
      const doc = await api.getScript(slug, name);
      buf = { name, source: doc.source, saved: doc.source };
      session.buffers.set(name, buf);
    }
    Object.assign(session, { name, source: buf.source, saved: buf.saved });
    window.localStorage.setItem(lastKey(slug), name);
    persistTabs();
    show();
  };

  /** Show the session's script in a fresh editor state (no undo across files). */
  const show = () => {
    stopPlayback();
    stepStage = [];
    stepIdx = 0;
    backdrop = null;
    backdropChapterLoaded = null;
    prevCastKeys = new Set();
    result = null;
    cursorLine = 1;
    shownLine = -1;
    editor?.setState(createState(session.source));
    renderStatus();
    renderScriptTabs();
    renderProblems();
    renderPreview();
    renderTree();
    loadCatalog();
    void loadBackdrop();
  };

  const open = (name: string, source: string, saved: string) => {
    syncActiveBuffer(session);
    if (!session.tabs.includes(name)) session.tabs.push(name);
    session.buffers.set(name, { name, source, saved });
    Object.assign(session, { name, source, saved });
    window.localStorage.setItem(lastKey(slug), name);
    persistTabs();
    show();
  };

  const load = (name: string) => {
    if (name === session.name) return;
    void activateTab(name).catch(fail);
  };

  const renderTree = () => {
    const names = new Set(list.scripts.map((s) => s.name));
    if (session.name) names.add(session.name);
    const stored = folders.filter((n) => n.kind === "folder" || names.has(n.id));
    const nodes: AssetTreeNode[] = [
      ...stored.map((n) => ({ ...n, fixedName: n.kind === "asset" })),
      ...[...names]
        .filter((id) => !stored.some((n) => n.id === id))
        .map((id): AssetTreeNode => ({ id, name: id, kind: "asset", parentId: null, fixedName: true })),
    ];
    for (const node of nodes) {
      if (node.kind === "asset") node.badge = chapterTitleOf(node.id) ?? undefined;
    }
    const tree = feAssetTree({
      nodes,
      selectedId: session.name,
      assetLabel: "scripts",
      onSelect: (node) => {
        if (node?.kind === "asset") load(node.id);
      },
      onChange: (next) => {
        folders = next.map(({ id, name, kind, parentId }) => ({ id, name, kind, parentId }));
        const scripts = folders;
        folderSaves = folderSaves.then(() => api.putFolders(slug, { scripts })).catch(fail);
      },
    });
    treeHost.replaceChildren(
      feButton("+ New Script", { variant: "gold", onClick: newScript }),
      tree,
    );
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
            open(name, template(name, chapterOf(name)), "");
            void save().then(loadCatalog);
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
          session.buffers.delete(name);
          session.tabs = session.tabs.filter((t) => t !== name);
          const next = session.tabs[0] ?? list.scripts[0]?.name ?? null;
          if (next) {
            await activateTab(next);
          } else {
            Object.assign(session, { name: null, source: "", saved: "" });
            persistTabs();
            show();
          }
        }).catch(fail);
      },
    });
  };

  const insertBackground = () => {
    if (!editor || !session.name) return;
    void api
      .getBackgrounds()
      .then((bgs) => {
        showIconPickerModal({
          title: "Pick Conversation Background",
          options: bgs.map((b) => ({
            value: b.key,
            label: b.name,
            meta: `${b.key} (#${b.id})`,
            iconUrl: assetUrl.background(b.id),
          })),
          value: bgs[0]?.key ?? "house",
          iconSize: 120,
          placeholder: "Search backgrounds (Castle, Village, Forest, Night…)",
          onSelect: (val) => {
            if (!editor) return;
            const head = editor.state.selection.main.head;
            const line = editor.state.doc.lineAt(head);
            const indent = line.text.match(/^\s*/)?.[0] ?? "  ";
            const snippet = `${indent}+setBackground(${val})\n`;
            editor.dispatch({ changes: { from: line.from, insert: snippet } });
            editor.focus();
          },
        });
      })
      .catch(fail);
  };

  root.replaceChildren(
    el(
      "div",
      { class: "fe-cutscene" },
      feWindow("Scripts", [treeHost]),
      feWindow("RPGScript", [
        scriptTabsHost,
        el(
          "div",
          { class: "showcase-row", style: "gap: 8px; margin-bottom: 8px;" },
          feButton("+ Background…", { onClick: insertBackground }),
          feButton("Format", { variant: "primary", title: "Shift+Alt+F", onClick: formatCurrent }),
          feButton("Save", { variant: "success", title: "Ctrl+S", onClick: () => void save() }),
          feButton("Delete", { variant: "danger", onClick: remove }),
          title,
          status,
        ),
        editorHost,
        problemsBar,
        problems,
      ]),
      feWindow("Sacred Stones Stage", [tabs, preview]),
    ),
  );
  editor = new EditorView({ parent: editorHost });
  activeSave = () => (session.name ? save() : null);
  show();
}
