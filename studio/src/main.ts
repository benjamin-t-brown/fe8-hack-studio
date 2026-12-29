import "./ui/fe-ui.css";
import { api, ApiError, WorkspaceState } from "./api";
import { el, feBadge, feButton, feStatBar, feWindow, showConfirmModal, showToast } from "./ui/components";
import { dropPersistedState } from "./ui/persist";
import { openBrowserPlayer } from "./components/BrowserPlayer";
import { renderAssets } from "./views/AssetsView";
import { dropCampaignSession, renderCampaign, saveActiveCampaign, savePendingCampaign, selectedChapter } from "./views/CampaignView";
import { charactersSaved, dropCharacterSession, renderCharacterEditor } from "./views/CharacterEditorView";
import { classesSaved, dropClassSession, renderClassEditor, selectClass } from "./views/ClassEditorView";
import { dropScriptSession, openScriptName, renderCutsceneEditor, saveActiveScript, savePendingScript, selectScript } from "./views/CutsceneEditorView";
import { dropItemSession, itemsSaved, renderItemEditor } from "./views/ItemEditorView";
import { closeOtherMap, dropMapSession, mapIsDirty, renderMapEditor, saveActiveMap, savePendingMap } from "./views/MapEditorView";
import { renderProjectSelect } from "./views/ProjectSelectView";
import { renderTerrains, terrainsSaved } from "./views/TerrainsView";

const root = document.getElementById("app")!;

// --- 1. Top App Bar ---
const projectBadge = feBadge("NO PROJECT", "flag");
const triggerSave = () => {
  if (saveActiveMap() || saveActiveCampaign() || (activeView === "cutscene" && saveActiveScript())) return;
  const auto =
    activeView === "items" ||
    activeView === "terrains" ||
    activeView === "assets" ||
    activeView === "characters" ||
    activeView === "classes";
  showToast(auto ? "Changes in this view save automatically" : "Nothing to save in this view");
};

window.addEventListener("keydown", (e) => {
  if (e.defaultPrevented) return;
  if ((e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey && e.key.toLowerCase() === "s") {
    e.preventDefault();
    triggerSave();
  }
});

const appBar = el(
  "header",
  { class: "fe-appbar" },
  el(
    "div",
    { class: "fe-appbar__brand" },
    el("div", { class: "fe-crest" }, "FE"),
    el(
      "div",
      {},
      el("div", { class: "fe-appbar__title" }, "FE8 HACK STUDIO"),
      el("div", { style: "font-size: 12px; color: var(--fe-text-dim);" }, "Fire Emblem 8 Rom Hack Engine"),
    ),
  ),
  el(
    "div",
    { class: "fe-appbar__actions" },
    projectBadge,
    feButton("Save", {
      variant: "gold",
      title: "Ctrl+S",
      onClick: triggerSave,
    }),
    feButton("▶ Test in Browser", { variant: "primary", onClick: () => void testInBrowser().catch(reportError) }),
    feButton("Test in Native Engine", { variant: "saphryn", onClick: () => void testNative().catch(reportError) }),
    feButton("⚙ Settings", {
      title: "Configure external sprite editor (Aseprite, Paint.NET, etc.)",
      onClick: () =>
        void api
          .getSettings()
          .then((settings) => {
            const asepriteInput = el("input", {
              class: "fe-input",
              placeholder: settings.detectedAseprite || "e.g. C:\\Program Files\\Aseprite\\Aseprite.exe (blank = auto-detect)",
            });
            asepriteInput.value = settings.asepriteExe;
            const pdnInput = el("input", {
              class: "fe-input",
              placeholder: settings.detectedPaintDotNet || "e.g. C:\\Program Files\\paint.net\\paintdotnet.exe (blank = auto-detect)",
            });
            pdnInput.value = settings.paintDotNetExe;
            showConfirmModal(
              "Studio Settings",
              [
                el(
                  "div",
                  { class: "showcase-col", style: "gap: 12px;" },
                  el(
                    "div",
                    { class: "showcase-col", style: "gap: 6px;" },
                    el(
                      "label",
                      { class: "fe-field" },
                      el(
                        "span",
                        { class: "fe-label", style: "display: inline-flex; align-items: center; gap: 6px;" },
                        el("img", {
                          src: "/icons/aseprite.png",
                          alt: "",
                          width: "16",
                          height: "16",
                          style: "display: block; image-rendering: pixelated;",
                        }),
                        "Aseprite Executable",
                      ),
                      asepriteInput,
                    ),
                    el(
                      "div",
                      { class: "showcase-row", style: "gap: 8px; align-items: center; justify-content: space-between; flex-wrap: wrap;" },
                      el(
                        "span",
                        { style: "font-size: 12px; opacity: 0.85;" },
                        settings.detectedAseprite ? `Detected: ${settings.detectedAseprite}` : "Not auto-detected",
                      ),
                      feButton("Install FE8 Palettes into Aseprite", {
                        variant: "gold",
                        onClick: () =>
                          void api
                            .installAsepritePalettes()
                            .then((res) => showToast(`Installed ${res.files.length} FE8 palettes to ${res.path}`, "success"))
                            .catch(reportError),
                      }),
                    ),
                  ),
                  el(
                    "div",
                    { class: "showcase-col", style: "gap: 6px;" },
                    el(
                      "label",
                      { class: "fe-field" },
                      el(
                        "span",
                        { class: "fe-label", style: "display: inline-flex; align-items: center; gap: 6px;" },
                        el("img", {
                          src: "/icons/paintdotnet.png",
                          alt: "",
                          width: "16",
                          height: "16",
                          style: "display: block;",
                        }),
                        "Paint.NET Executable",
                      ),
                      pdnInput,
                    ),
                    el(
                      "div",
                      { class: "showcase-row", style: "gap: 8px; align-items: center; justify-content: space-between; flex-wrap: wrap;" },
                      el(
                        "span",
                        { style: "font-size: 12px; opacity: 0.85;" },
                        settings.detectedPaintDotNet ? `Detected: ${settings.detectedPaintDotNet}` : "Not auto-detected",
                      ),
                      feButton("Install FE8 Palettes into Paint.NET", {
                        variant: "gold",
                        onClick: () =>
                          void api
                            .installPaintDotNetPalettes()
                            .then((res) => showToast(`Installed ${res.files.length} FE8 palettes to ${res.path}`, "success"))
                            .catch(reportError),
                      }),
                    ),
                  ),
                  el(
                    "div",
                    { style: "font-size: 12px; opacity: 0.75;" },
                    "Leave either field blank to auto-detect. Saved locally in .studio-settings.json.",
                  ),
                ),
              ],
              {
                onOkay: () =>
                  void api
                    .putSettings({
                      asepriteExe: asepriteInput.value.trim(),
                      paintDotNetExe: pdnInput.value.trim(),
                    })
                    .then(() => showToast("Saved editor settings", "success"))
                    .catch(reportError),
              },
            );
          })
          .catch(reportError),
    }),
  ),
);

// --- 2. Palette & Typography ---
const swatches = [
  ["Navy Frame", "#223260"],
  ["Parchment", "#fbf4dc"],
  ["Gold Trim", "#ffe878"],
  ["Player Blue", "#2e74e8"],
  ["Enemy Red", "#d43434"],
  ["NPC Green", "#2ca848"],
  ["Saphryn Cyan", "#24b8d8"],
];

const paletteSection = feWindow("1. Palette & Typography", [
  el(
    "div",
    { class: "showcase-col" },
    el(
      "div",
      { class: "showcase-row" },
      ...swatches.map(([name, hex]) =>
        el("div", { class: "swatch" }, el("span", { class: "swatch__chip", style: `background:${hex}` }), `${name} ${hex}`),
      ),
    ),
    el(
      "div",
      { style: "display: grid; gap: 6px; padding-top: 4px;" },
      el("div", { style: "font-family: var(--fe-font-pixel); font-size: 14px; color: var(--fe-gold-bright);" }, "CHAPTER 1: THE QUIET ROAD"),
      el("div", { style: "font-family: var(--fe-font-hud); font-size: 13px; color: var(--fe-silver-light);" }, "HUD FONT — HP 24/24  POW 12  SPH 08  HIT 94  CRT 15"),
      el("div", { style: "font-size: 17px;" }, "UI & Dialogue Body — Readable pixel-styled text for scripts, descriptions, and inspectors."),
    ),
  ),
]);

// --- 3. Buttons & Map Toolbar ---
let activeTool = "Brush";
const toolNames = ["Brush", "Rect", "Fill", "Pick", "Teleporter", "PushBlock", "Grid"];
const toolButtons: HTMLButtonElement[] = [];

const refreshTools = () => {
  toolButtons.forEach((btn, i) => {
    btn.classList.toggle("is-active", toolNames[i] === activeTool);
  });
};

const buttonsSection = feWindow("2. Buttons & Map Toolbar", [
  el(
    "div",
    { class: "showcase-col" },
    el(
      "div",
      { class: "showcase-row" },
      feButton("Default", { onClick: () => showToast("Default clicked") }),
      feButton("Primary (Player)", { variant: "primary", onClick: () => showToast("Player action", "info") }),
      feButton("Danger (Enemy)", { variant: "danger", onClick: () => showToast("Deleted enemy wave", "danger") }),
      feButton("Success (NPC)", { variant: "success", onClick: () => showToast("Build OK in 0.32s", "success") }),
      feButton("Saphryn", { variant: "saphryn", onClick: () => showToast("Saphryn Fragment charged!") }),
      feButton("Gold", { variant: "gold", onClick: () => showToast("Exported MyHack.bps", "success") }),
      feButton("Disabled", { disabled: true }),
    ),
    el("div", { class: "fe-label", style: "margin-top: 6px;" }, "Map Editor Toolstrip (click to toggle)"),
    el(
      "div",
      { class: "showcase-row" },
      ...toolNames.map((name) => {
        const b = feButton(name, {
          variant: "icon",
          active: name === activeTool,
          onClick: () => {
            activeTool = name;
            refreshTools();
            showToast(`Tool: ${name}`);
          },
        });
        toolButtons.push(b);
        return b;
      }),
    ),
  ),
]);

// --- 4. Interactive Tabs (Editor Views + Multi-Floor Switcher) ---
const tabLabels = ["Map", "Units & Waves", "Triggers", "Cutscenes", "Metadata"];
const floorLabels = ["Floor 0: Overworld", "Floor 1: Port Town", "Floor 2: Crypt"];
let activeTab = 0;
let activeFloor = 0;

const tabStatus = el("div", { style: "padding: 12px; background: var(--fe-navy-950); border: 2px solid var(--fe-navy-600);" });
const tabRow = el("div", { class: "fe-tabs" });
const floorRow = el("div", { class: "fe-tabs" });

const renderTabs = () => {
  tabRow.replaceChildren(
    ...tabLabels.map((lbl, idx) =>
      el(
        "button",
        {
          type: "button",
          class: idx === activeTab ? "fe-tab is-active" : "fe-tab",
          onClick: () => {
            activeTab = idx;
            renderTabs();
          },
        },
        lbl,
      ),
    ),
  );
  floorRow.replaceChildren(
    ...floorLabels.map((lbl, idx) =>
      el(
        "button",
        {
          type: "button",
          class: idx === activeFloor ? "fe-tab is-active" : "fe-tab",
          onClick: () => {
            activeFloor = idx;
            renderTabs();
          },
        },
        lbl,
      ),
    ),
  );
  tabStatus.textContent = `Active Panel: ${tabLabels[activeTab]}  |  Active Floor: ${floorLabels[activeFloor]}`;
};
renderTabs();

const tabsSection = feWindow("3. Tabs & Multi-Floor Switcher", [
  el("div", { class: "showcase-col" }, tabRow, floorRow, tabStatus),
]);

// --- 5. Form Controls (Map Metadata & Split Damage) ---
const splitLabel = el("span", { class: "fe-badge fe-badge--enemy" }, "50% PHYS / 50% FIRE");
const formSection = feWindow("4. Form Controls & Inspectors", [
  el(
    "div",
    { class: "showcase-col" },
    el(
      "div",
      { style: "display: grid; grid-template-columns: 1fr 1fr; gap: 10px;" },
      el("div", { class: "fe-field" }, el("label", { class: "fe-label" }, "Chapter Title"), el("input", { class: "fe-input", value: "The Quiet Road" })),
      el(
        "div",
        { class: "fe-field" },
        el("label", { class: "fe-label" }, "Tileset"),
        el(
          "select",
          { class: "fe-select" },
          el("option", {}, "01 — Plains & Road (Prologue)"),
          el("option", {}, "0E — Castle Interior"),
          el("option", {}, "18 — Port Town"),
        ),
      ),
    ),
    el(
      "div",
      { class: "showcase-row" },
      el("label", { class: "fe-check-row" }, el("input", { type: "checkbox", checked: true }), "Enemy-less Start"),
      el("label", { class: "fe-check-row" }, el("input", { type: "checkbox" }), "Fog of War"),
      el("label", { class: "fe-check-row" }, el("input", { type: "radio", name: "win", checked: true }), "Rout"),
      el("label", { class: "fe-check-row" }, el("input", { type: "radio", name: "win" }), "Seize"),
    ),
    el(
      "div",
      { class: "fe-field" },
      el("div", { class: "showcase-row", style: "justify-content: space-between;" }, el("label", { class: "fe-label" }, "Weapon Damage Split"), splitLabel),
      el("input", {
        class: "fe-range",
        type: "range",
        min: "0",
        max: "100",
        step: "10",
        value: "50",
        onInput: (e) => {
          const v = Number((e.target as HTMLInputElement).value);
          splitLabel.textContent = `${100 - v}% PHYS / ${v}% FIRE`;
        },
      }),
    ),
  ),
]);

// --- 6. Unit Cards, Stat Bars & Badges ---
const unitsSection = feWindow("5. Unit Cards, Stat Bars & Badges", [
  el(
    "div",
    { class: "showcase-col" },
    el(
      "div",
      { class: "showcase-row" },
      feBadge("PLAYER", "player"),
      feBadge("ENEMY", "enemy"),
      feBadge("NPC", "npc"),
      feBadge("SAPHRYN", "saphryn"),
      feBadge("AREA", "area"),
      feBadge("LOCA", "loca"),
      feBadge("FLAG 8", "flag"),
    ),
    el(
      "div",
      { class: "fe-unit-card is-selected" },
      el("div", { class: "fe-unit-card__sprite" }, "EIR"),
      el(
        "div",
        {},
        el("div", { style: "font-weight: 700;" }, "Eirika  ", feBadge("LORD", "player")),
        el("div", { style: "font-size: 13px; color: var(--fe-text-dim);" }, "Pos (2, 8) • Affinity: Light • Counter-Ready"),
      ),
      feBadge("FLR 0", "flag"),
    ),
    el(
      "div",
      { class: "fe-unit-card fe-unit-card--enemy" },
      el("div", { class: "fe-unit-card__sprite" }, "RDR"),
      el(
        "div",
        {},
        el("div", { style: "font-weight: 700;" }, "Raider  ", feBadge("AMBUSH", "enemy")),
        el("div", { style: "font-size: 13px; color: var(--fe-text-dim);" }, "Wave: ambush • Pos (11, 8) • Affinity: Fire"),
      ),
      feBadge("FLAG 8", "flag"),
    ),
    el(
      "div",
      { class: "showcase-col", style: "gap: 6px; padding-top: 4px;" },
      feStatBar("HP", 20, 24, "hp"),
      feStatBar("POW", 12, 20, "gold"),
      feStatBar("SPH", 15, 20, "saphryn"),
      feStatBar("CRIT", 6, 20, "danger"),
    ),
  ),
]);

// --- 7. Tile Palette & Map Cursor ---
const mockTiles = [
  ["PLA", "#4c9440", "Plains (Mov 1, Def 0)"],
  ["RD", "#c8a868", "Road (Mov 1, Def 0)"],
  ["FOR", "#286830", "Forest (Mov 2, Avo 20)"],
  ["MTN", "#7c6858", "Mountain (Mov 4, Def 1)"],
  ["RIV", "#3070c8", "River (Impassable)"],
  ["HSE", "#a85438", "House / Switch (LOCA)"],
  ["TEL", "#24b8d8", "Teleporter Pad (Pair A)"],
  ["PSH", "#9c8252", "Pushable Block"],
  ["PLT", "#e0b038", "Pressure Plate (Flag 9)"],
  ["CNV", "#6858a8", "Conveyor Belt (East →)"],
  ["WAL", "#5c6478", "Cracked Wall (HP 20)"],
  ["STR", "#d46834", "Stairs → Floor 1"],
];

let selectedTile = 0;
const tileInfo = el("div", { style: "font-family: var(--fe-font-hud); font-size: 11px; color: var(--fe-gold-bright);" });
const tileGrid = el("div", { class: "fe-tile-grid" });

const renderTiles = () => {
  tileGrid.replaceChildren(
    ...mockTiles.map(([code, bg], idx) =>
      el(
        "button",
        {
          type: "button",
          class: idx === selectedTile ? "fe-tile is-selected" : "fe-tile",
          style: `background: ${bg};`,
          onClick: () => {
            selectedTile = idx;
            renderTiles();
          },
        },
        code,
      ),
    ),
  );
  tileInfo.textContent = `Selected: ${mockTiles[selectedTile][2]}`;
};
renderTiles();

const tileSection = feWindow("6. Tile Palette & FE Map Cursor", [
  el("div", { class: "showcase-col" }, tileGrid, tileInfo),
]);

// --- 8. Dialogue Box, R-Info HelpBox & Cutscene Timeline ---
const dialogueSection = feWindow("7. Dialogue Preview, R-Info HelpBox & Script Steps", [
  el(
    "div",
    { class: "showcase-col" },
    el(
      "div",
      { class: "fe-dialogue-stage" },
      el(
        "div",
        { class: "fe-dialogue-bubble" },
        el(
          "p",
          { class: "fe-dialogue__text" },
          "Trust me. I don't pick fights I cannot win.",
          el("span", { class: "fe-dialogue__caret", "aria-hidden": "true" }),
        ),
      ),
      el(
        "div",
        { class: "fe-dialogue-cast" },
        el("div", { class: "fe-dialogue__portrait" }, "80×72\nEPHRAIM"),
        el("div", { class: "fe-dialogue__portrait", style: "opacity: 0.65;" }, "80×72\nFORDE"),
      ),
    ),
    el(
      "div",
      { class: "fe-helpbox" },
      el("div", { class: "fe-helpbox__header" }, "R-INFO HELPBOX — SAPHRYN (SPH)"),
      el("div", { style: "font-size: 14px;" }, "Governs efficiency & charge capacity when activating Saphryn Fragments (Jump, Flight, Artillery)."),
    ),
    el(
      "div",
      { class: "showcase-col", style: "gap: 6px;" },
      el(
        "div",
        { class: "fe-script-step" },
        el("div", { class: "fe-script-step__left" }, feBadge("LOAD1", "enemy"), el("span", {}, "Spawn wave "), feBadge("ambush", "flag")),
        feButton("▲", { variant: "icon" }),
      ),
      el(
        "div",
        { class: "fe-script-step" },
        el("div", { class: "fe-script-step__left" }, feBadge("SAY", "player"), el("span", {}, "Eirika: \"An ambush!\"")),
        feButton("▼", { variant: "icon" }),
      ),
      el(
        "div",
        { class: "fe-script-step fe-script-step--warn" },
        el("div", { class: "fe-script-step__left" }, feBadge("WARN", "enemy"), el("span", {}, "Unknown flag ID 'gate_open' referenced")),
        feButton("Fix", { variant: "gold", onClick: () => showToast("Created flag 'gate_open' (ID 9)", "success") }),
      ),
    ),
  ),
]);

// --- 9. Sacred Stones Modal Window Preview (Inline + Live Pop-up) ---
let selectedChoice = 1;
const menuChoices = ["Fighter", "Pirate"];
const menuList = el("div", { class: "fe-menu-list" });
const renderMenu = () => {
  menuList.replaceChildren(
    ...menuChoices.map((name, idx) =>
      el(
        "button",
        {
          type: "button",
          class: idx === selectedChoice ? "fe-menu-item is-selected" : "fe-menu-item",
          onClick: () => {
            selectedChoice = idx;
            renderMenu();
          },
        },
        name,
      ),
    ),
  );
};
renderMenu();

const parchmentSection = el(
  "div",
  { class: "showcase-grid-2" },
  el(
    "section",
    { class: "fe-modal-frame" },
    el("div", { class: "fe-modal-frame__title" }, "8. Sacred Stones Modal Window Style"),
    el("p", { style: "margin: 0 0 12px; font-size: 17px;" }, "Tough brawlers who call the sea their home. Equip: Axes."),
    menuList,
    el(
      "div",
      { class: "showcase-row", style: "margin-top: 14px;" },
      feButton("Open Confirm Modal", {
        variant: "gold",
        onClick: () =>
          showConfirmModal(
            "Confirm Chapter Action",
            [el("p", { style: "margin: 0; font-size: 17px;" }, "Save changes to ch01.json and rebuild MyHack.gba?")],
            {
              onOkay: () => showToast("Confirmed — rebuilding MyHack.gba...", "success"),
              onCancel: () => showToast("Cancelled"),
            },
          ),
      }),
    ),
  ),
  feWindow(
    "9. Parchment Panel Variant",
    [
      el("p", { style: "margin: 0 0 10px;" }, "Classic FE8 parchment panel for battle forecasts, chapter briefings, or R-menu stat summaries."),
      el(
        "div",
        { class: "showcase-row", style: "justify-content: flex-end;" },
        feButton("OKAY", { variant: "primary", onClick: () => showToast("OKAY clicked", "success") }),
        feButton("CANCEL", { onClick: () => showToast("CANCEL clicked") }),
      ),
    ],
    "parchment",
  ),
);

// Assemble interactive view switcher (Project Select, Map Editor, Cutscene Editor, Item Editor, UI Kit)
const uiKitView = el(
  "main",
  { class: "showcase-shell" },
  paletteSection,
  el("div", { class: "showcase-grid-2" }, buttonsSection, tabsSection),
  el("div", { class: "showcase-grid-2" }, formSection, unitsSection),
  el("div", { class: "showcase-grid-2" }, tileSection, dialogueSection),
  parchmentSection,
);

// --- Workspace: active project (this browser) + per-project state (server) ---
const PROJECT_KEY = "fe-studio-project";
const VIEW_KEY = "fe-studio-view";
const urlParams = new URLSearchParams(window.location.search);
const urlProject = urlParams.get("project");
const urlApp = urlParams.get("app");
const urlScript = urlParams.get("script");

let activeSlug = urlProject || window.localStorage.getItem(PROJECT_KEY);
let workspace: WorkspaceState | null = null;
let activeView = urlApp || window.localStorage.getItem(VIEW_KEY) || "projects";
if (urlScript && activeSlug) selectScript(activeSlug, urlScript);
let saving: Promise<unknown> = Promise.resolve();
let opening = 0;
let workspaceReady: Promise<void> = Promise.resolve();

const reportError = (error: unknown) => showToast(error instanceof Error ? error.message : String(error), "danger");

/** Saves are chained so an older state can never overwrite a newer one. */
function saveState(): void {
  if (!activeSlug || !workspace) return;
  const slug = activeSlug;
  const state = { ...workspace };
  saving = saving.then(() => api.putState(slug, state)).catch(reportError);
}

function clearProject(): void {
  opening++;
  activeSlug = null;
  workspace = null;
  window.localStorage.removeItem(PROJECT_KEY);
  projectBadge.textContent = "NO PROJECT";
}

/** Load a project's saved workspace. `restore` also reopens its last active tab. */
async function openProject(slug: string, restore: boolean): Promise<void> {
  const mine = ++opening;
  activeSlug = slug;
  workspace = null;
  window.localStorage.setItem(PROJECT_KEY, slug);
  try {
    await saving;
    const [project, state] = await Promise.all([api.getProject(slug), api.getState(slug)]);
    if (mine !== opening) return;
    projectBadge.textContent = project.name.toUpperCase();
    workspace = state;
    if (restore) {
      activeView = state.activeApp;
    } else {
      state.activeApp = activeView;
      saveState();
    }
  } catch (error) {
    if (mine !== opening) return;
    if (error instanceof ApiError && error.status === 404) clearProject();
    else reportError(error);
  }
}

// --- Playtesting ---

/** Save every unsaved edit of the project. The map goes first: the campaign save builds on it. */
async function savePending(slug: string): Promise<void> {
  await savePendingMap(slug);
  await savePendingCampaign(slug);
  await savePendingScript(slug);
  await Promise.all([terrainsSaved(), itemsSaved(), charactersSaved(), classesSaved()]);
}

/** The project's chapters and the one the user is working on. */
async function playtestTarget(slug: string) {
  const [{ chapters }, scripts] = await Promise.all([api.getCampaign(slug), api.listScripts(slug)]);
  const ids = new Set(chapters.map((c) => c.id));
  const candidates = [
    activeView === "campaign" ? selectedChapter(slug) : null,
    activeView === "cutscene" ? scripts.scripts.find((s) => s.name === openScriptName(slug))?.chapter : null,
    activeView === "map" ? chapters.find((c) => c.map === workspace?.map)?.id : null,
    workspace?.chapter,
    chapters.find((c) => c.map === workspace?.map)?.id,
  ];
  const chapter = candidates.find((id): id is string => !!id && ids.has(id)) ?? chapters[0]?.id ?? null;
  return { chapters, chapter };
}

function rememberChapter(chapter: string | null): void {
  if (!workspace || workspace.chapter === chapter) return;
  workspace.chapter = chapter;
  saveState();
}

async function testInBrowser(): Promise<void> {
  const slug = activeSlug;
  if (!slug) return showToast("Open a project in Project Select first");
  await workspaceReady;
  const { chapters, chapter } = await playtestTarget(slug);
  rememberChapter(chapter);
  openBrowserPlayer({
    slug,
    chapters,
    chapter,
    onChapter: rememberChapter,
    savePending: async () => {
      await savePending(slug);
      renderView(); // refresh the "unsaved" badges behind the player
    },
  });
}

let launching = false;

async function testNative(): Promise<void> {
  const slug = activeSlug;
  if (!slug) return showToast("Open a project in Project Select first");
  if (launching) return;
  launching = true;
  try {
    await workspaceReady;
    const { chapter } = await playtestTarget(slug);
    rememberChapter(chapter);
    showToast("Saving, building and launching super-sacred-stones…");
    await savePending(slug);
    renderView();
    const result = await api.launchNative(slug, chapter);
    for (const warning of result.build.warnings.slice(0, 3)) showToast(warning);
    showToast(result.build.quickBoot ? `Launched: pick New Game to start ${chapter}` : "Launched super-sacred-stones", "success");
  } finally {
    launching = false;
  }
}

const views: Array<{ id: string; label: string; render: () => HTMLElement }> = [
  {
    id: "projects",
    label: "Project Select",
    render: () =>
      renderProjectSelect({
        activeSlug,
        onOpen: (project) => {
          workspaceReady = openProject(project.slug, false);
        },
        onUpdated: (project) => {
          if (project.slug === activeSlug) projectBadge.textContent = project.name.toUpperCase();
        },
        onDeleted: (slug) => {
          dropMapSession(slug);
          dropCampaignSession(slug);
          dropItemSession(slug);
          dropCharacterSession(slug);
          dropClassSession(slug);
          dropScriptSession(slug);
          dropPersistedState(slug);
          if (slug === activeSlug) clearProject();
        },
      }),
  },
  {
    id: "map",
    label: "Map Editor",
    render: () =>
      renderMapEditor({
        slug: activeSlug,
        ready: Promise.all([workspaceReady, terrainsSaved(), classesSaved()]),
        workspace: () => workspace,
        saveState,
        editClass,
        editScript,
      }),
  },
  {
    id: "campaign",
    label: "Campaign / Chapters",
    render: () => renderCampaign({ slug: activeSlug, ready: workspaceReady, editMap, editScript }),
  },
  { id: "terrains", label: "Terrains & Tilesets", render: () => renderTerrains(activeSlug, workspaceReady) },
  { id: "cutscene", label: "Script Editor", render: () => renderCutsceneEditor(activeSlug, workspaceReady) },
  { id: "assets", label: "Portraits & Sprites", render: () => renderAssets(activeSlug, workspaceReady) },
  { id: "characters", label: "Characters", render: () => renderCharacterEditor(activeSlug, workspaceReady) },
  { id: "classes", label: "Classes", render: () => renderClassEditor(activeSlug, workspaceReady) },
  { id: "items", label: "Item Editor", render: () => renderItemEditor(activeSlug, workspaceReady) },
  { id: "uikit", label: "UI Kit", render: () => uiKitView },
];

/** Jump from another view to the Script Editor with `scriptFile` selected. */
function editScript(scriptFile: string): void {
  const slug = activeSlug;
  if (!slug) return;
  selectScript(slug, scriptFile);
  activeView = "cutscene";
  if (workspace) {
    workspace.activeApp = "cutscene";
    saveState();
  }
  renderView();
}

/** Jump from another view to the Class Editor with `classId` selected. */
function editClass(classId: number): void {
  const slug = activeSlug;
  if (!slug) return;
  selectClass(slug, classId);
  activeView = "classes";
  if (workspace) {
    workspace.activeApp = "classes";
    saveState();
  }
  renderView();
}

/** Jump from another view to the Map Editor with `mapId` open. */
function editMap(mapId: string): void {
  const slug = activeSlug;
  if (!slug) return;
  const go = () => {
    closeOtherMap(slug, mapId);
    activeView = "map";
    if (workspace) {
      Object.assign(workspace, { activeApp: "map", map: mapId, floor: 0, pan: { x: 0, y: 0 } });
      saveState();
    }
    renderView();
  };
  // Unsaved edits can only belong to the open map; keep them unless the user agrees.
  if (mapIsDirty(slug) && workspace?.map !== mapId) {
    showConfirmModal("Discard Unsaved Changes?", [el("p", {}, "The Map Editor has unsaved edits to another map.")], { onOkay: go });
  } else {
    go();
  }
}

const navBar = el("nav", { class: "mockup-nav-bar" });
const viewport = el("div", {});

const renderView = () => {
  const current = views.find((v) => v.id === activeView) ?? views[0];
  window.localStorage.setItem(VIEW_KEY, current.id);
  navBar.replaceChildren(
    ...views.map((v) =>
      el(
        "button",
        {
          type: "button",
          class: v.id === current.id ? "fe-tab is-active" : "fe-tab",
          onClick: () => {
            activeView = v.id;
            if (workspace) {
              workspace.activeApp = v.id;
              saveState();
            }
            renderView();
          },
        },
        v.label,
      ),
    ),
  );
  viewport.replaceChildren(current.render());
};

root.append(appBar, navBar, viewport);
// Restore before the first render so the saved tab is what appears (unless URL specifies an app).
if (activeSlug) workspaceReady = openProject(activeSlug, !urlApp);
void workspaceReady.then(renderView);
