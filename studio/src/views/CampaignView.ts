/**
 * Campaign / Chapters: chapter order, per-chapter settings, map assignment and
 * progression. Edits are a draft until Save Campaign; units, waves and triggers
 * stay with the Map Editor.
 */
import { api, CampaignChapter, Catalog, FolderNode, ScriptList } from "../api";
import { AssetTreeNode, Child, el, feAssetTree, feBadge, feButton, feWindow, showConfirmModal, showToast } from "../ui/components";
import { loadViewState, saveViewState } from "../ui/persist";
import { dropMapSession, mapIsDirty, setMapFolders } from "./MapEditorView";

interface Draft {
  chapters: CampaignChapter[];
  features: Record<string, boolean>;
  saved: string;
  selected: string | null;
}

const FEATURE_META: Array<{ key: string; label: string; desc: string }> = [
  {
    key: "defaultFastConfig",
    label: "Default Fast Options",
    desc: "New Game starts with Text Speed Max, Game Speed Fast, and Combat Animations Off.",
  },
  {
    key: "defaultDetailedForecast",
    label: "Default Detailed Combat Forecast",
    desc: "New Game starts with Combat Info set to Detail (shows Dmg, Hit, Crit, and ×2 immediately).",
  },
  {
    key: "stationaryMapBattleBanner",
    label: "Stationary Map-Battle Banner",
    desc: "Keeps the no-animation map-battle HUD fixed at the bottom instead of jumping.",
  },
  {
    key: "uiPolish",
    label: "UI Polish (Soft Hit Flash)",
    desc: "Replaces harsh pure-white combat hit flash with a softer white palette tint.",
  },
  {
    key: "crashGuards",
    label: "Vanilla Crash Guards",
    desc: "Bounds-checks vanilla AI map lookups before indexing gBmMapUnit.",
  },
  {
    key: "dangerZone",
    label: "Danger Zone Overlay",
    desc: "Press Select on the map in Player Phase to show or hide every enemy's attack range in red. Hidden while menus and other screens are open.",
  },
  {
    key: "supportHearts",
    label: "Support Hearts",
    desc: "A small pink heart floats over units that gain support points at the start of a turn (turn 2 onwards).",
  },
  {
    key: "enemyPhaseSkip",
    label: "Enemy Phase Skip (Start)",
    desc: "Press Start in Enemy or NPC phase to fast-forward it. In a battle it skips only that battle. Stops for dialogue, events, a blue unit's death, Game Over and Player Phase.",
  },
  {
    key: "mapHpBars",
    label: "Map HP Bars",
    desc: "Tiny HP bars under damaged map sprites, plus a marker on enemies that drop an item.",
  },
  {
    key: "growthDisplay",
    label: "Growth Rate Display (Select)",
    desc: "Press Select on the first stat screen page to swap stat values for growth rates (%).",
  },
  {
    key: "mapBattleStats",
    label: "Map-Battle Combat Stats",
    desc: "With combat animations off, shows each fighter's Dmg, Hit, Crit and attack speed beside the HP boxes (-- when the defender cannot counter).",
  },
];

const snapshot = (chapters: CampaignChapter[], features: Record<string, boolean>) =>
  JSON.stringify({ chapters, features });

const drafts = new Map<string, Draft>();
let activeSave: (() => Promise<boolean> | null) | null = null;

const isDirty = (draft: Draft) => snapshot(draft.chapters, draft.features) !== draft.saved;

window.addEventListener("beforeunload", (e) => {
  if ([...drafts.values()].some(isDirty)) e.preventDefault();
});

export function dropCampaignSession(slug: string): void {
  drafts.delete(slug);
}

/** Save from outside the view (app bar). Null when the Campaign view is not showing. */
export function saveActiveCampaign(): Promise<boolean> | null {
  return activeSave ? activeSave() : null;
}

/** Save this project's unsaved campaign edits, whichever view is showing. */
export async function savePendingCampaign(slug: string): Promise<void> {
  const draft = drafts.get(slug);
  if (!draft || !isDirty(draft)) return;
  const sent = snapshot(draft.chapters, draft.features);
  const parsed = JSON.parse(sent) as { chapters: CampaignChapter[]; features: Record<string, boolean> };
  const result = await api.putCampaign(slug, parsed.chapters, parsed.features);
  if (snapshot(draft.chapters, draft.features) === sent) {
    draft.chapters = result.chapters;
    draft.features = { ...(result.features ?? {}) };
  }
  draft.saved = snapshot(result.chapters, result.features ?? {});
  dropMapSession(slug);
}

/** The chapter selected in the Campaign view. */
export function selectedChapter(slug: string): string | null {
  return drafts.get(slug)?.selected ?? null;
}

const VICTORY: Array<[string, string]> = [
  ["defeat_all", "Rout (defeat all)"],
  ["defeat_boss", "Defeat boss"],
  ["seize", "Seize"],
  ["survive", "Survive"],
  ["escape", "Escape"],
];

const fail = (error: unknown) => showToast(error instanceof Error ? error.message : String(error), "danger");
const dim = "font-size: 12px; color: var(--fe-text-dim);";
const note = (text: string) => el("div", { style: dim }, text);
const row = (...children: Child[]) => el("div", { class: "showcase-row", style: "gap: 8px;" }, ...children);
const field = (label: string, control: Node) =>
  el("div", { class: "fe-field" }, el("label", { class: "fe-label" }, label), control);

function select(options: Array<[string, string]>, value: string, onChange: (value: string) => void): HTMLSelectElement {
  const control = el("select", { class: "fe-select" }, ...options.map(([v, label]) => el("option", { value: v }, label)));
  control.value = value;
  control.addEventListener("change", () => onChange(control.value));
  return control;
}

export interface CampaignViewContext {
  slug: string | null;
  ready: Promise<unknown>;
  /** Switch to the Map Editor with this map open. */
  editMap: (mapId: string) => void;
  /** Switch to the Script Editor with this script open. */
  editScript?: (scriptName: string) => void;
}

interface Data {
  slug: string;
  draft: Draft;
  catalog: Catalog;
  folders: FolderNode[];
  scriptFiles: string[];
  scriptFunctions: NonNullable<ScriptList["functions"]>;
}

export function renderCampaign(ctx: CampaignViewContext): HTMLElement {
  activeSave = null;
  const root = el("div", {}, feWindow("Campaign / Chapters", [note(ctx.slug ? "Loading…" : "Open a project in Project Select first.")]));
  const slug = ctx.slug;
  if (!slug) return root;
  void (async () => {
    await ctx.ready;
    const [campaign, catalog, folders, scripts] = await Promise.all([
      api.getCampaign(slug),
      api.getCatalog(slug),
      api.getFolders(slug),
      api.listScripts(slug),
    ]);
    let draft = drafts.get(slug);
    if (!draft || !isDirty(draft)) {
      const savedSelected = loadViewState(slug, "campaign", { selected: null as string | null }).selected;
      const selected = draft?.selected ?? savedSelected ?? campaign.chapters[0]?.id ?? null;
      const features = { ...(campaign.features ?? {}) };
      draft = { chapters: campaign.chapters, features, saved: snapshot(campaign.chapters, features), selected };
      drafts.set(slug, draft);
    }
    if (!root.isConnected) return; // the user switched tabs while this was loading
    mount(
      root,
      {
        slug,
        draft,
        catalog,
        folders: folders.maps,
        scriptFiles: scripts.scripts.map((s) => s.name),
        scriptFunctions: scripts.functions ?? [],
      },
      ctx,
    );
  })().catch((error) => {
    root.replaceChildren(
      feWindow("Campaign / Chapters", [note(`Could not load the campaign: ${error instanceof Error ? error.message : error}`)]),
    );
  });
  return root;
}

function mount(root: HTMLElement, data: Data, ctx: CampaignViewContext): void {
  const { slug, draft } = data;
  const listHost = el("div", { class: "showcase-col", style: "gap: 8px;" });
  const detailHost = el("div", { class: "showcase-col" });
  const statusHost = el("div", {});
  let dragged: string | null = null;
  let folderSaves: Promise<unknown> = Promise.resolve();

  const current = () => draft.chapters.find((c) => c.id === draft.selected) ?? draft.chapters[0];
  const mapName = (id: string) =>
    data.folders.find((n) => n.id === id)?.name ??
    (data.catalog.maps as Array<{ id: string; name?: string }>).find((m) => m.id === id)?.name ??
    id;
  const chapterLabel = (chapter: CampaignChapter) => `${chapter.id.toUpperCase()} — ${chapter.title || "Untitled"}`;

  const renderStatus = () => {
    saveViewState(slug, "campaign", { selected: draft.selected });
    statusHost.replaceChildren(isDirty(draft) ? feBadge("UNSAVED CHANGES", "enemy") : feBadge("SAVED", "npc"));
  };
  /** After a change that shows up in the list. */
  const touched = () => {
    renderList();
    renderStatus();
  };
  /** After a change that also alters which controls the inspector shows. */
  const renderAll = () => {
    touched();
    renderDetail();
  };

  const save = async (): Promise<boolean> => {
    if (mapIsDirty(slug)) {
      showToast("Save your Map Editor changes before saving the campaign", "danger");
      return false;
    }
    const sent = snapshot(draft.chapters, draft.features);
    try {
      const parsed = JSON.parse(sent) as { chapters: CampaignChapter[]; features: Record<string, boolean> };
      const result = await api.putCampaign(slug, parsed.chapters, parsed.features);
      if (snapshot(draft.chapters, draft.features) === sent) {
        draft.chapters = result.chapters;
        draft.features = { ...(result.features ?? {}) };
      }
      draft.saved = snapshot(result.chapters, result.features ?? {});
      dropMapSession(slug); // the Map Editor reloads chapters and map assignments
      showToast("Campaign saved", "success");
      if (root.isConnected) renderAll();
      return true;
    } catch (error) {
      fail(error);
      return false;
    }
  };

  const move = (id: string, to: number) => {
    const from = draft.chapters.findIndex((c) => c.id === id);
    if (from < 0 || to < 0 || to >= draft.chapters.length || from === to) return;
    const [chapter] = draft.chapters.splice(from, 1);
    draft.chapters.splice(to, 0, chapter);
    renderAll();
  };

  const addChapter = () => {
    const used = new Set(draft.chapters.map((c) => c.id));
    let id = "";
    do {
      id = `ch_${Math.random().toString(36).slice(2, 10)}`;
    } while (used.has(id));
    const number = draft.chapters.length + 1;
    draft.chapters.push({
      id,
      kind: "playable",
      title: `Chapter ${number}`,
      objective: "Defeat all enemies",
      goal: "Rout",
      map: null,
      bgm: 0,
      fog: false,
      prepScreen: false,
      saveScreen: true,
      victory: "defeat_all",
      next: null,
      branches: [],
      openingScript: null,
      opening: [],
    });
    draft.selected = id;
    renderAll();
  };

  const renameChapter = (chapter: CampaignChapter) => {
    const input = el("input", { class: "fe-input", value: chapter.id, maxlength: "64" });
    showConfirmModal(
      "Rename Chapter ID",
      [
        el("p", { style: "margin: 0 0 8px;" }, "Letters, numbers, dashes, or underscores (e.g. prologue, 1, 2, ch01). Units, waves, and triggers move with it when you save."),
        field("Chapter ID", input),
      ],
      {
        onOkay: () => {
          const nextId = input.value.trim().toLowerCase();
          if (!/^[a-z0-9][a-z0-9_-]{0,63}$/.test(nextId)) {
            showToast("ID must start with a letter or number (a-z, 0-9, -, _)", "danger");
            return;
          }
          if (nextId === chapter.id) return;
          if (draft.chapters.some((c) => c.id === nextId)) {
            showToast(`Chapter ID "${nextId}" is already used`, "danger");
            return;
          }
          const oldId = chapter.id;
          if (!chapter.previousId) chapter.previousId = oldId;
          chapter.id = nextId;
          if (draft.selected === oldId) draft.selected = nextId;
          for (const other of draft.chapters) {
            if (other.next === oldId) other.next = nextId;
            for (const b of other.branches) {
              if (b.next === oldId) b.next = nextId;
            }
          }
          renderAll();
        },
      },
    );
    input.select();
  };

  const deleteChapter = (chapter: CampaignChapter) => {
    showConfirmModal(
      "Delete Chapter?",
      [el("p", {}, `Delete ${chapterLabel(chapter)}? Its file is removed when you save the campaign.`)],
      {
        onOkay: () => {
          draft.chapters = draft.chapters.filter((c) => c.id !== chapter.id);
          for (const other of draft.chapters) {
            if (other.next === chapter.id) other.next = null;
            other.branches = other.branches.filter((b) => b.next !== chapter.id);
          }
          draft.selected = draft.chapters[0]?.id ?? null;
          renderAll();
        },
      },
    );
  };

  const openLoadModal = (chapter: CampaignChapter) => {
    const known = new Set(data.catalog.maps.map((m) => m.id));
    const stored = data.folders.filter((n) => n.kind === "folder" || known.has(n.id));
    const missing = [...known].filter((id) => !stored.some((n) => n.id === id));
    const nodes: AssetTreeNode[] = [
      ...stored.map((n) => ({ ...n, fixedName: n.kind === "asset" })),
      ...missing.map((id): AssetTreeNode => ({ id, name: mapName(id), kind: "asset", parentId: null, fixedName: true })),
    ];
    for (const node of nodes) node.badge = draft.chapters.find((c) => c.map === node.id)?.id.toUpperCase();
    let picked: string | null = chapter.map;
    const assign = (id: string) => {
      chapter.map = id;
      renderAll();
    };
    const tree = feAssetTree({
      nodes,
      selectedId: picked,
      assetLabel: "maps",
      onSelect: (node) => (picked = node?.kind === "asset" ? node.id : null),
      onDoubleClickAsset: (node) => {
        close();
        assign(node.id);
      },
      onChange: (next) => {
        data.folders = next.map(({ id, name, kind, parentId }) => ({ id, name, kind, parentId }));
        const folders = data.folders;
        setMapFolders(slug, folders);
        folderSaves = folderSaves.then(() => api.putFolders(slug, { maps: folders })).catch(fail);
      },
    });
    const close = showConfirmModal("Load Map", [tree], {
      onOkay: () => {
        if (picked) assign(picked);
      },
    });
  };

  const editMap = async (mapId: string) => {
    if (isDirty(draft) && !(await save())) return;
    ctx.editMap(mapId);
  };

  function renderList(): void {
    listHost.replaceChildren(
      ...draft.chapters.map((chapter, index) => {
        const card = el(
          "div",
          {
            class: chapter.id === current()?.id ? "fe-unit-card fe-chapter is-selected" : "fe-unit-card fe-chapter",
            draggable: "true",
            onClick: () => {
              draft.selected = chapter.id;
              renderAll();
            },
          },
          el("span", { class: "fe-coord" }, `${index + 1}.`),
          el(
            "div",
            {},
            el("strong", {}, chapter.title || "Untitled"),
            el(
              "div",
              { style: dim },
              `${chapter.id.toUpperCase()} • ${
                chapter.kind === "cutscene" ? "Cutscene only" : chapter.map ? mapName(chapter.map) : "No map yet"
              }`,
            ),
          ),
          el(
            "div",
            { class: "showcase-row", style: "gap: 4px;" },
            ...([["▲", -1], ["▼", 1]] as const).map(([label, step]) =>
              el(
                "button",
                {
                  type: "button",
                  class: "fe-btn fe-btn--icon",
                  title: step < 0 ? "Move up" : "Move down",
                  disabled: index + step < 0 || index + step >= draft.chapters.length,
                  onClick: (e) => {
                    e.stopPropagation();
                    move(chapter.id, index + step);
                  },
                },
                label,
              ),
            ),
          ),
        );
        card.addEventListener("dragstart", (e) => {
          dragged = chapter.id;
          e.dataTransfer?.setData("text/plain", chapter.id);
        });
        card.addEventListener("dragover", (e) => {
          if (dragged) e.preventDefault();
        });
        card.addEventListener("drop", (e) => {
          e.preventDefault();
          if (dragged) move(dragged, index);
          dragged = null;
        });
        card.addEventListener("dragend", () => (dragged = null));
        return card;
      }),
    );
  }

  function renderDetail(): void {
    const chapter = current();
    if (!chapter) {
      detailHost.replaceChildren(note("This campaign has no chapters yet. Click + Add Chapter."));
      return;
    }
    const text = (key: "title" | "objective" | "goal") => {
      const control = el("input", { class: "fe-input", maxlength: "80" });
      control.value = chapter[key];
      control.addEventListener("input", () => {
        chapter[key] = control.value;
        touched();
      });
      return control;
    };
    const check = (label: string, key: "fog" | "prepScreen" | "saveScreen") => {
      const box = el("input", { type: "checkbox" });
      box.checked = chapter[key];
      box.addEventListener("change", () => {
        chapter[key] = box.checked;
        touched();
      });
      return el("label", { class: "fe-check-row" }, box, label);
    };
    const bgm = el("input", { class: "fe-input", type: "number", min: "0", max: "1023" });
    bgm.value = String(chapter.bgm);
    bgm.addEventListener("input", () => {
      chapter.bgm = Math.min(1023, Math.max(0, Math.round(Number(bgm.value) || 0)));
      touched();
    });

    const playable = chapter.kind === "playable";
    const others = draft.chapters.filter((c) => c.id !== chapter.id).map((c): [string, string] => [c.id, chapterLabel(c)]);

    const opening = el("textarea", { class: "fe-textarea fe-textarea--code", rows: "12", spellcheck: "false" });
    opening.value = JSON.stringify(chapter.opening, null, 2);
    opening.addEventListener("change", () => {
      try {
        const steps: unknown = JSON.parse(opening.value || "[]");
        if (!Array.isArray(steps) || !steps.every((s) => s && typeof s === "object" && !Array.isArray(s))) {
          throw new Error("expected a list of steps");
        }
        chapter.opening = steps as CampaignChapter["opening"];
        touched();
      } catch (error) {
        showToast(`Opening script not applied: ${error instanceof Error ? error.message : error}`, "danger");
      }
    });

    const branches = chapter.branches.map((branch, index) => {
      const flag = el("input", { class: "fe-input", placeholder: "flag name or id", maxlength: "32", style: "width: 160px;" });
      flag.value = branch.flag;
      flag.addEventListener("input", () => {
        branch.flag = flag.value;
        touched();
      });
      return row(
        el("span", { class: "fe-label" }, "If flag"),
        flag,
        el("span", { class: "fe-label" }, "go to"),
        select(others, branch.next, (value) => {
          branch.next = value;
          touched();
        }),
        feButton("✕", {
          variant: "icon",
          title: "Remove branch",
          onClick: () => {
            chapter.branches.splice(index, 1);
            renderAll();
          },
        }),
      );
    });

    const scriptFileOpts: Array<[string, string]> = [
      ["", "(None — match chapter ID or JSON steps)"],
      ...data.scriptFiles.map((name): [string, string] => [name, name]),
    ];
    if (chapter.rpgscript && !scriptFileOpts.some(([v]) => v === chapter.rpgscript)) {
      scriptFileOpts.push([chapter.rpgscript, `${chapter.rpgscript} (missing)`]);
    }

    const scriptOpts: Array<[string, string]> = [
      ["", "(Default — chapter JSON / #load@)"],
      ...data.scriptFunctions.map((fn): [string, string] => [
        fn.name,
        `${fn.trigger ? `#${fn.trigger}@` : "@"}${fn.name}  (${fn.file}.rpgscript)`,
      ]),
    ];
    if (chapter.openingScript && !scriptOpts.some(([v]) => v === chapter.openingScript)) {
      scriptOpts.push([chapter.openingScript, `@${chapter.openingScript} (missing)`]);
    }

    const mapId = chapter.map;
    const mapWindow = feWindow(
      "Map",
      [
        row(
          mapId ? feBadge(mapName(mapId), "area") : note("No map assigned."),
          feButton("Load Map...", { icon: "folderOpen", onClick: () => openLoadModal(chapter) }),
          feButton("Edit Map ->", { variant: "primary", disabled: !mapId, onClick: () => mapId && void editMap(mapId) }),
          feButton("Clear", {
            disabled: !mapId,
            onClick: () => {
              chapter.map = null;
              renderAll();
            },
          }),
        ),
      ],
      "inset",
    );

    detailHost.replaceChildren(
      el(
        "div",
        { class: "showcase-row", style: "justify-content: space-between;" },
        row(
          el("strong", { class: "fe-itemtitle" }, chapter.id.toUpperCase()),
          feButton("Rename ID", { onClick: () => renameChapter(chapter) }),
        ),
        feButton("Delete Chapter", { variant: "danger", onClick: () => deleteChapter(chapter) }),
      ),
      el(
        "div",
        { class: "fe-formgrid" },
        field("Chapter Title", text("title")),
        field(
          "Chapter Type",
          select([["playable", "Playable Map Chapter"], ["cutscene", "Cutscene Only"]], chapter.kind, (value) => {
            chapter.kind = value as CampaignChapter["kind"];
            if (chapter.kind === "cutscene") {
              chapter.map = null;
              chapter.prepScreen = false;
            }
            renderAll();
          }),
        ),
        field("Objective", text("objective")),
        field("Short Goal", text("goal")),
        field("BGM Song ID (0 = default)", bgm),
      ),
      playable
        ? field("Victory Condition", select(VICTORY, chapter.victory, (value) => {
            chapter.victory = value;
            touched();
          }))
        : "",
      row(
        playable ? check("Fog of War", "fog") : null,
        playable ? check("Prep Screen", "prepScreen") : null,
        check("Save Screen before next chapter", "saveScreen"),
      ),
      playable ? mapWindow : note("Runs the opening script, then NEXT_CHAPTER. No map required."),
      note("Linked Script File attaches a .rpgscript to this chapter (its #load@ runs at start, and its #turn@/#area@/#action@/@victory attach here). On Chapter Start optionally overrides #load@ with a specific function from any script."),
      field(
        "Linked Script File",
        row(
          select(scriptFileOpts, chapter.rpgscript ?? "", (value) => {
            chapter.rpgscript = value || null;
            renderAll();
          }),
          ctx.editScript && chapter.rpgscript
            ? feButton("Edit Script →", {
                variant: "primary",
                onClick: () => ctx.editScript!(chapter.rpgscript!),
              })
            : null,
        ),
      ),
      field(
        "On Chapter Start (RPGScript Function)",
        select(scriptOpts, chapter.openingScript ?? "", (value) => {
          chapter.openingScript = value || null;
          touched();
        }),
      ),
      feWindow(
        "Progression",
        [
          el(
            "div",
            { class: "showcase-col", style: "gap: 8px;" },
            field(
              "Next Chapter",
              select(
                [["", "Following chapter in this list"], ["end", "End of campaign"], ...others],
                chapter.next ?? "",
                (value) => {
                  chapter.next = value || null;
                  touched();
                },
              ),
            ),
            ...branches,
            row(
              feButton("+ Route Branch", {
                disabled: !others.length,
                onClick: () => {
                  chapter.branches.push({ flag: "route_b", next: others[0][0] });
                  renderAll();
                },
              }),
            ),
          ),
        ],
        "inset",
      ),
      field("Opening Script (JSON steps)", opening),
      note("Only playable chapters with a ROM slot are compiled today; cutscene and progression settings are saved to the project."),
    );
  }

  const featuresHost = el("div", { class: "showcase-col", style: "gap: 8px;" });
  const renderFeatures = () => {
    featuresHost.replaceChildren(
      ...FEATURE_META.map((feat) => {
        const box = el("input", { type: "checkbox" });
        box.checked = Boolean(draft.features[feat.key]);
        box.addEventListener("change", () => {
          draft.features[feat.key] = box.checked;
          renderStatus();
        });
        return el(
          "div",
          { class: "showcase-col", style: "gap: 2px;" },
          el("label", { class: "fe-check" }, box, feat.label),
          note(feat.desc),
        );
      }),
    );
  };

  activeSave = () => (root.isConnected ? save() : null);
  root.replaceChildren(
    el(
      "div",
      { class: "mockup-2pane fe-campaign" },
      el(
        "div",
        { class: "showcase-col" },
        feWindow("Chapter Order", [
          el(
            "div",
            { class: "showcase-col" },
            row(
              feButton("+ Add Chapter", { variant: "gold", onClick: addChapter }),
              feButton("Save Campaign", { variant: "success", onClick: () => void save() }),
            ),
            statusHost,
            listHost,
            note("Drag or use ▲▼ to reorder."),
          ),
        ]),
        feWindow("Compile-Time ROM Features", [
          featuresHost,
          note("Compiled into both MyHack.gba and MyHack.bps when enabled (all off by default)."),
        ]),
      ),
      feWindow("Chapter Settings", [detailHost]),
    ),
  );
  renderFeatures();
  renderAll();
}
