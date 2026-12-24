import { AssetTreeNode, el, feAssetTree, feBadge, feButton, feStatBar, feWindow, showConfirmModal, showToast } from "./ui/components";
import { IconName } from "./ui/icons";

/* ==========================================================================
   1. PROJECT SELECT MOCKUP
   ========================================================================== */
export function renderProjectSelect(): HTMLElement {
  const projects = [
    {
      name: "Saphryn Chronicles",
      slug: "projects/saphryn-chronicles",
      baseRom: "FE8 US (Clean)",
      chapters: 2,
      edits: "+4 items · +2 portraits · +1 map",
      updated: "Just now",
      active: true,
    },
    {
      name: "The Quiet Road (Starter Slice)",
      slug: "projects/quiet-road",
      baseRom: "FE8 US (Clean)",
      chapters: 1,
      edits: "1 map · 3 dialogue strings",
      updated: "Yesterday",
      active: false,
    },
    {
      name: "Conveyor & Push-Block Sandbox",
      slug: "projects/mechanics-lab",
      baseRom: "FE8 US (Clean)",
      chapters: 1,
      edits: "+3 terrains · +2 items",
      updated: "3 days ago",
      active: false,
    },
  ];

  return el(
    "div",
    { class: "mockup-shell" },
    el(
      "div",
      { class: "showcase-row", style: "justify-content: space-between;" },
      el(
        "div",
        {},
        el("div", { style: "font-family: var(--fe-font-pixel); font-size: 14px; color: var(--fe-gold-bright);" }, "SELECT PROJECT"),
        el("div", { style: "font-size: 14px; color: var(--fe-text-dim); margin-top: 4px;" }, "Each project is a lightweight overlay on top of the vanilla FE8 US ROM catalog."),
      ),
      feButton("+ New Project", {
        variant: "gold",
        onClick: () =>
          showConfirmModal(
            "Create New Hack Project",
            [
              el(
                "div",
                { class: "showcase-col" },
                el("div", { class: "fe-field" }, el("label", { class: "fe-label" }, "Project Name"), el("input", { class: "fe-input", value: "My New Campaign" })),
                el(
                  "div",
                  { class: "fe-field" },
                  el("label", { class: "fe-label" }, "Starting Template"),
                  el(
                    "select",
                    { class: "fe-select" },
                    el("option", {}, "Clean Vanilla FE8 Catalog (0 overrides)"),
                    el("option", {}, "1-Map Ambush Starter Slice"),
                  ),
                ),
              ),
            ],
            {
              onOkay: () => showToast("Created projects/my-new-campaign/", "success"),
            },
          ),
      }),
    ),
    el(
      "div",
      { class: "showcase-col", style: "gap: 14px;" },
      ...projects.map((p) =>
        el(
          "div",
          { class: p.active ? "fe-window" : "fe-window fe-window--inset", style: "padding: 14px 16px;" },
          el(
            "div",
            { class: "showcase-row", style: "justify-content: space-between; align-items: flex-start;" },
            el(
              "div",
              { class: "showcase-col", style: "gap: 4px;" },
              el(
                "div",
                { class: "showcase-row" },
                el("strong", { style: "font-family: var(--fe-font-hud); font-size: 14px; color: var(--fe-gold-bright);" }, p.name),
                p.active ? feBadge("ACTIVE", "player") : feBadge("INACTIVE", "flag"),
                feBadge(`${p.chapters} CH`, "gold"),
              ),
              el("div", { style: "font-size: 13px; color: var(--fe-text-dim);" }, `${p.slug}  •  ${p.baseRom}  •  ${p.edits}  •  Edited ${p.updated}`),
            ),
            el(
              "div",
              { class: "showcase-row" },
              feButton("Open", { variant: "primary", onClick: () => showToast(`Switched workspace to ${p.name}`, "success") }),
              feButton("Duplicate", { onClick: () => showToast(`Duplicated ${p.name}`) }),
              feButton("Export .bps", { variant: "saphryn", onClick: () => showToast(`Exported ${p.name}.bps (733 B)`, "success") }),
              feButton("Delete", {
                variant: "danger",
                onClick: () =>
                  showConfirmModal(
                    "Delete Project?",
                    [el("p", { style: "margin: 0;" }, `Permanently delete "${p.name}"? Base FE8 ROM is untouched.`)],
                    { onOkay: () => showToast(`Deleted ${p.name}`, "danger") },
                  ),
              }),
            ),
          ),
        ),
      ),
    ),
    feWindow(
      "Base ROM Catalog (Read-Only Overlay Source)",
      [
        el(
          "div",
          { class: "showcase-row", style: "justify-content: space-between;" },
          el(
            "div",
            { style: "font-size: 14px;" },
            "Fire Emblem - The Sacred Stones (USA, Australia).gba  ",
            feBadge("VERIFIED", "npc"),
          ),
          el(
            "div",
            { class: "showcase-row" },
            feBadge("188 ITEMS (67 FREE)", "flag"),
            feBadge("170 PORTRAITS", "flag"),
            feBadge("107 SPRITES (148 FREE)", "flag"),
            feBadge("65 TERRAINS", "flag"),
          ),
        ),
      ],
      "inset",
    ),
  );
}

/* ==========================================================================
   2. MAP EDITOR MOCKUP
   ========================================================================== */
export function renderMapEditor(): HTMLElement {
  const tools: Array<{ name: string; icon: IconName }> = [
    { name: "Select", icon: "select" },
    { name: "Brush", icon: "brush" },
    { name: "Rect", icon: "rect" },
    { name: "Fill", icon: "fill" },
    { name: "Eyedropper", icon: "pick" },
    { name: "Unit", icon: "unit" },
    { name: "Trigger", icon: "trigger" },
    { name: "Teleporter", icon: "portal" },
    { name: "Push Block", icon: "block" },
  ];
  let activeTool = "Brush";
  let activeFloor = 0;
  let activeInspTab = 0;
  let selectedCell: [number, number] = [3, 5];

  const rows = [
    "PPPMMMMMPPPPPPP",
    "PPMMFF..MMMMPPP",
    "PMFF......FFMMP",
    "MFF.........FFM",
    "FF......FF....F",
    "F..H....F......",
    "...............",
    "..FF.......FF..",
    "RRRRRRRRRRRRRRR",
    "..........F....",
    ".FF..WW.....FF.",
    "FFFFWWWWFFFFFFF",
  ].map((r) => r.split(""));

  const terrainBrushes: Array<{ id: string; code: string; name: string; color: string; tiles: number }> = [
    { id: "road", code: "R", name: "Road (Auto-Tile)", color: "#c8a868", tiles: 11 },
    { id: "river", code: "W", name: "River (Auto-Tile)", color: "#3070c8", tiles: 11 },
    { id: "forest", code: "F", name: "Forest (Auto-Tile)", color: "#2b6e34", tiles: 11 },
    { id: "mtn", code: "M", name: "Mountain (Auto-Tile)", color: "#7a6654", tiles: 11 },
  ];
  let paletteMode: "terrain" | "raw" = "terrain";
  let activeTerrain = "R";

  const tileColor: Record<string, string> = {
    ".": "#529c46",
    R: "#c8a868",
    F: "#2b6e34",
    M: "#7a6654",
    P: "#584a3e",
    W: "#3070c8",
    H: "#a85438",
  };
  const tileName: Record<string, string> = {
    ".": "Plains (Mov 1, Def 0)",
    R: "Road (Mov 1, Def 0)",
    F: "Forest (Mov 2, Avo 20)",
    M: "Mountain (Mov 4, Def 1)",
    P: "Peak (Flier only)",
    W: "River (Impassable)",
    H: "House / Switch (LOCA)",
  };

  const units: Record<string, { label: string; team: "player" | "enemy" }> = {
    "2,8": { label: "EIR", team: "player" },
    "1,8": { label: "STH", team: "player" },
    "11,8": { label: "RDR", team: "enemy" },
    "11,5": { label: "LNC", team: "enemy" },
    "9,2": { label: "RDR", team: "enemy" },
  };

  const statusFooter = el("div", { class: "mockup-statusbar" });
  const gridHost = el("div", { class: "mockup-mapgrid" });
  const toolHost = el("div", { class: "showcase-row", style: "gap: 6px;" });
  const floorHost = el("div", { class: "fe-tabs" });
  const inspTabsHost = el("div", { class: "fe-tabs" });
  const inspBody = el("div", { class: "showcase-col", style: "margin-top: 10px;" });

  const paletteTabsHost = el("div", { class: "fe-tabs" });
  const paletteBodyHost = el("div", { class: "showcase-col", style: "gap: 6px;" });

  const renderAll = () => {
    paletteTabsHost.replaceChildren(
      el(
        "button",
        {
          type: "button",
          class: paletteMode === "terrain" ? "fe-tab is-active" : "fe-tab",
          style: "padding: 5px 8px; font-size: 10px;",
          onClick: () => {
            paletteMode = "terrain";
            renderAll();
          },
        },
        "Terrain",
      ),
      el(
        "button",
        {
          type: "button",
          class: paletteMode === "raw" ? "fe-tab is-active" : "fe-tab",
          style: "padding: 5px 8px; font-size: 10px;",
          onClick: () => {
            paletteMode = "raw";
            renderAll();
          },
        },
        "Raw Tiles",
      ),
    );

    if (paletteMode === "terrain") {
      paletteBodyHost.replaceChildren(
        ...terrainBrushes.map((tb) =>
          el(
            "button",
            {
              type: "button",
              class: activeTerrain === tb.code ? "fe-unit-card is-selected" : "fe-unit-card",
              style: "grid-template-columns: 24px 1fr auto; padding: 5px 8px; text-align: left;",
              onClick: () => {
                activeTerrain = tb.code;
                activeTool = "Brush";
                renderAll();
              },
            },
            el("span", { style: `width:20px;height:20px;background:${tb.color};border:2px solid var(--fe-navy-border);display:block;` }),
            el("span", { style: "font-size: 13px; color: var(--fe-text-light);" }, tb.name),
            feBadge(`${tb.tiles}T`, "flag"),
          ),
        ),
        el("div", { style: "font-size: 11px; color: var(--fe-text-dim);" }, "Click any map cell with Brush active to auto-tile edges/corners."),
      );
    } else {
      paletteBodyHost.replaceChildren(
        el(
          "div",
          { class: "fe-tile-grid", style: "grid-template-columns: repeat(4, 36px);" },
          ...Object.entries(tileColor).map(([k, col]) =>
            el(
              "button",
              {
                type: "button",
                class: k === activeTerrain ? "fe-tile is-selected" : "fe-tile",
                style: `background:${col};`,
                onClick: () => {
                  activeTerrain = k;
                  activeTool = "Brush";
                  renderAll();
                },
              },
              k,
            ),
          ),
        ),
      );
    }

    toolHost.replaceChildren(
      ...tools.map((t) =>
        feButton("", {
          variant: "icon",
          icon: t.icon,
          title: t.name,
          active: t.name === activeTool,
          onClick: () => {
            activeTool = t.name;
            renderAll();
          },
        }),
      ),
    );

    const floors = ["Floor 0: Overworld", "Floor 1: Quiet Road", "+ Floor"];
    floorHost.replaceChildren(
      ...floors.map((f, i) =>
        el(
          "button",
          {
            type: "button",
            class: i === activeFloor ? "fe-tab is-active" : "fe-tab",
            onClick: () => {
              if (i === 2) {
                showToast("Added Floor 2: Hidden Cellar", "success");
                return;
              }
              activeFloor = i;
              renderAll();
            },
          },
          f,
        ),
      ),
    );

    gridHost.replaceChildren();
    for (let y = 0; y < rows.length; y++) {
      for (let x = 0; x < rows[y].length; x++) {
        const ch = rows[y][x];
        const isArea = x === 7 && y >= 5 && y <= 9;
        const isSel = selectedCell[0] === x && selectedCell[1] === y;
        const u = units[`${x},${y}`];
        const cell = el(
          "button",
          {
            type: "button",
            class: isSel ? "mockup-cell is-selected" : "mockup-cell",
            style: `background:${tileColor[ch] || "#444"};${isArea ? "box-shadow: inset 0 0 0 3px #9060e0;" : ""}`,
            title: `(${x},${y}) ${tileName[ch]}`,
            onClick: () => {
              selectedCell = [x, y];
              if (activeTool === "Brush") {
                rows[y][x] = activeTerrain;
              }
              renderAll();
            },
          },
          u
            ? el("span", { class: `mockup-unit-dot mockup-unit-dot--${u.team}` }, u.label)
            : ch === "H"
              ? el("span", { class: "mockup-loca-dot" }, "SW")
              : "",
        );
        gridHost.append(cell);
      }
    }

    const [sx, sy] = selectedCell;
    const ch = rows[sy][sx];
    statusFooter.textContent = `Cursor (${sx}, ${sy})  |  Tile: ${tileName[ch]}  |  Tool: ${activeTool}  |  State auto-saved`;

    const inspTabs = ["Selection", "Units", "Triggers", "Meta"];
    inspTabsHost.replaceChildren(
      ...inspTabs.map((t, i) =>
        el(
          "button",
          {
            type: "button",
            class: i === activeInspTab ? "fe-tab is-active" : "fe-tab",
            onClick: () => {
              activeInspTab = i;
              renderAll();
            },
          },
          t,
        ),
      ),
    );

    if (activeInspTab === 0) {
      const u = units[`${sx},${sy}`];
      inspBody.replaceChildren(
        el("div", { class: "fe-label" }, `Tile (${sx}, ${sy})`),
        el("div", { style: "font-size: 14px;" }, tileName[ch]),
        u
          ? el(
              "div",
              { class: u.team === "enemy" ? "fe-unit-card fe-unit-card--enemy" : "fe-unit-card" },
              el("div", { class: "fe-unit-card__sprite" }, u.label),
              el("div", {}, el("strong", {}, u.label), el("div", { style: "font-size: 12px; color: var(--fe-text-dim);" }, u.team === "enemy" ? "Wave: ambush (Flag 8)" : "Starting Player Unit")),
              feBadge(u.team.toUpperCase(), u.team),
            )
          : el("div", { style: "font-size: 13px; color: var(--fe-text-dim);" }, "No unit on this tile."),
        ch === "H"
          ? el(
              "div",
              { class: "fe-window fe-window--inset", style: "padding: 10px;" },
              el("div", { class: "showcase-row" }, feBadge("LOCA SWITCH", "loca"), feBadge("FLAG 8", "flag")),
              el("div", { style: "font-size: 13px; margin: 6px 0;" }, "Runs script: ambush"),
              feButton("Open in Cutscene Editor →", { variant: "primary", onClick: () => showToast("Jump to script 'ambush'") }),
            )
          : el("div", {}),
      );
    } else if (activeInspTab === 1) {
      inspBody.replaceChildren(
        el("div", { class: "fe-label" }, "Player Starting Units (2)"),
        el("div", { class: "fe-unit-card" }, el("div", { class: "fe-unit-card__sprite" }, "EIR"), el("div", {}, "Eirika (2,8)"), feBadge("LORD", "player")),
        el("div", { class: "fe-unit-card" }, el("div", { class: "fe-unit-card__sprite" }, "STH"), el("div", {}, "Seth (1,8)"), feBadge("PAL", "player")),
        el("div", { class: "fe-label", style: "margin-top: 6px;" }, "Wave: ambush (3)"),
        el("div", { class: "fe-unit-card fe-unit-card--enemy" }, el("div", { class: "fe-unit-card__sprite" }, "RDR"), el("div", {}, "Raider ×2, Lancer ×1"), feBadge("FLAG 8", "flag")),
      );
    } else if (activeInspTab === 2) {
      inspBody.replaceChildren(
        el("div", { class: "fe-script-step" }, el("div", { class: "fe-script-step__left" }, feBadge("AREA", "area"), "(7,5)-(7,9) → ambush")),
        el("div", { class: "fe-script-step" }, el("div", { class: "fe-script-step__left" }, feBadge("LOCA", "loca"), "(3,5) Switch → ambush")),
        feButton("+ Add Trigger", { variant: "gold", onClick: () => showToast("Click map to place new trigger") }),
      );
    } else {
      inspBody.replaceChildren(
        el("div", { class: "fe-field" }, el("label", { class: "fe-label" }, "Chapter Name"), el("input", { class: "fe-input", value: "The Quiet Road" })),
        el("div", { class: "fe-field" }, el("label", { class: "fe-label" }, "Objective"), el("input", { class: "fe-input", value: "Rout the ambush" })),
        el("label", { class: "fe-check-row" }, el("input", { type: "checkbox", checked: true }), "Enemy-less start (Flag 8)"),
      );
    }
  };
  renderAll();

  const mapTreeNodes: AssetTreeNode[] = [
    { id: "f_campaign", name: "Campaign", kind: "folder", parentId: null },
    { id: "f_act1", name: "Act 1 — Borderland", kind: "folder", parentId: "f_campaign" },
    { id: "ch01", name: "ch01 — The Quiet Road", kind: "asset", parentId: "f_act1", badge: "CH01", meta: "15×12" },
    { id: "ch02", name: "ch02 — Port Harbor", kind: "asset", parentId: "f_act1", badge: "CH02", meta: "20×16" },
    { id: "f_overworld", name: "Overworld & Towns", kind: "folder", parentId: null },
    { id: "ow01", name: "Outer World — South Coast", kind: "asset", parentId: "f_overworld", badge: "FLR0", meta: "24×18" },
    { id: "twn01", name: "Town Interior — Docks", kind: "asset", parentId: "f_overworld", badge: "FLR1", meta: "16×14" },
    { id: "f_sandbox", name: "Mechanics Sandboxes", kind: "folder", parentId: null },
    { id: "sb01", name: "Conveyor & Push-Block Lab", kind: "asset", parentId: "f_sandbox", badge: "TEST", meta: "15×12" },
  ];
  let loadedMapName = "ch01 — The Quiet Road";
  const loadedMapBadge = feBadge(loadedMapName, "flag");

  const openLoadMapModal = () => {
    let picked: AssetTreeNode | null = mapTreeNodes.find((n) => n.name === loadedMapName) ?? null;
    const tree = feAssetTree({
      nodes: mapTreeNodes,
      selectedId: picked?.id ?? null,
      assetLabel: "maps",
      onSelect: (n) => {
        picked = n;
      },
      onDoubleClickAsset: (n) => {
        loadedMapName = n.name;
        loadedMapBadge.textContent = loadedMapName;
        document.querySelector(".fe-modal-backdrop")?.remove();
        showToast(`Loaded map: ${n.name}`, "success");
      },
    });
    showConfirmModal("Load Map (Virtual Folder Explorer)", [tree], {
      onOkay: () => {
        if (picked && picked.kind === "asset") {
          loadedMapName = picked.name;
          loadedMapBadge.textContent = loadedMapName;
          showToast(`Loaded map: ${picked.name}`, "success");
        } else {
          showToast("Select a map file (not a folder) to load.", "danger");
        }
      },
    });
  };

  return el(
    "div",
    { class: "mockup-3pane" },
    // Left rail
    feWindow("Tools & Tileset", [
      el(
        "div",
        { class: "showcase-col" },
        toolHost,
        el(
          "div",
          { class: "showcase-row" },
          feButton("", { variant: "icon", icon: "undo", title: "Undo", onClick: () => showToast("Undo") }),
          feButton("", { variant: "icon", icon: "redo", title: "Redo", onClick: () => showToast("Redo") }),
          feButton("2×", { variant: "icon", active: true, title: "Map Zoom" }),
        ),
        el("div", { class: "fe-label" }, "Overlays"),
        el("label", { class: "fe-check-row" }, el("input", { type: "checkbox", checked: true }), "Grid & Coordinates"),
        el("label", { class: "fe-check-row" }, el("input", { type: "checkbox", checked: true }), "AREA / LOCA Triggers"),
        el("label", { class: "fe-check-row" }, el("input", { type: "checkbox" }), "Terrain Mov/Def"),
        el("div", { class: "fe-label" }, "Palette (01 Plains)"),
        paletteTabsHost,
        paletteBodyHost,
      ),
    ]),
    // Center viewport
    el(
      "div",
      { class: "showcase-col", style: "gap: 10px;" },
      el(
        "div",
        { class: "showcase-row", style: "justify-content: space-between;" },
        loadedMapBadge,
        feButton("Load Map...", { variant: "gold", onClick: openLoadMapModal }),
      ),
      floorHost,
      el("div", { class: "fe-window fe-window--inset", style: "padding: 12px; overflow: auto;" }, gridHost),
      statusFooter,
    ),
    // Right inspector
    feWindow("Inspector", [inspTabsHost, inspBody]),
  );
}

/* ==========================================================================
   3. CUTSCENE EDITOR MOCKUP
   ========================================================================== */
export function renderCutsceneEditor(): HTMLElement {
  const steps = [
    { op: "FADE", badge: "flag" as const, summary: "Fade in from black (speed 16)", speaker: "Seth", text: "(Scene fades in on The Quiet Road...)", emote: "None" },
    { op: "CAMERA", badge: "area" as const, summary: "Pan camera to (11, 6)", speaker: "Seth", text: "(Camera pans across the empty bridge...)", emote: "None" },
    { op: "EMOTE", badge: "saphryn" as const, summary: "Eirika: Shock (!) + step back", speaker: "Eirika", text: "(Eirika flashes [!] emote & steps back 1 tile)", emote: "Shock (!)" },
    { op: "LOAD1", badge: "enemy" as const, summary: "Spawn wave 'ambush' (3 units)", speaker: "Eirika", text: "An ambush! Watch the bridge!", emote: "Shock (!)" },
    { op: "SAY", badge: "player" as const, summary: "Seth: \"The road is far too quiet...\"", speaker: "Seth", text: "The road is far too quiet. Watch the crossing ahead, and that old switch.", emote: "Serious" },
    { op: "FLAG", badge: "gold" as const, summary: "Set Flag 8 (ambush_triggered)", speaker: "Seth", text: "(Flag 8 enabled — Defeat-All victory now armed)", emote: "None" },
  ];

  let selStep = 4;
  const stageText = el("p", { class: "fe-dialogue__text" });
  const stageEmote = el("div", {});
  const timelineHost = el("div", { class: "showcase-col", style: "gap: 6px;" });
  const propsHost = el("div", { class: "showcase-col" });

  const renderAll = () => {
    const cur = steps[selStep];
    stageText.replaceChildren(cur.text, el("span", { class: "fe-dialogue__caret", "aria-hidden": "true" }));
    stageEmote.replaceChildren(feBadge(`STEP ${selStep + 1}/${steps.length}: ${cur.op}`, cur.badge), " ", feBadge(`POSE: ${cur.emote}`, "saphryn"));

    timelineHost.replaceChildren(
      ...steps.map((s, idx) =>
        el(
          "div",
          {
            class: idx === selStep ? "fe-script-step is-selected-row" : "fe-script-step",
            style: "cursor: pointer;",
            onClick: () => {
              selStep = idx;
              renderAll();
            },
          },
          el("div", { class: "fe-script-step__left" }, el("span", { style: "font-family: var(--fe-font-hud); font-size: 10px; color: var(--fe-text-dim);" }, `${idx + 1}.`), feBadge(s.op, s.badge), el("span", {}, s.summary)),
          el("div", { class: "showcase-row", style: "gap: 4px;" }, feButton("▲", { variant: "icon" }), feButton("▼", { variant: "icon" })),
        ),
      ),
    );

    propsHost.replaceChildren(
      el("div", { class: "fe-field" }, el("label", { class: "fe-label" }, "Command Type"), el("input", { class: "fe-input", value: cur.op })),
      el(
        "div",
        { class: "fe-field" },
        el("label", { class: "fe-label" }, "Speaker Portrait (Base ROM + Custom)"),
        el(
          "select",
          { class: "fe-select" },
          el("option", { selected: cur.speaker === "Seth" }, "0x04 — Seth (Vanilla)"),
          el("option", { selected: cur.speaker === "Eirika" }, "0x02 — Eirika (Vanilla)"),
          el("option", {}, "0xAB — Custom Commander (New)"),
        ),
      ),
      el(
        "div",
        { class: "fe-field" },
        el("label", { class: "fe-label" }, "Sprite Pose / Emote (FF4-style)"),
        el(
          "select",
          { class: "fe-select" },
          el("option", {}, "None"),
          el("option", {}, "Shock (!) + Hop"),
          el("option", {}, "Sweat Drop"),
          el("option", {}, "Kneel / Injured"),
          el("option", {}, "Raise Weapon"),
        ),
      ),
      el("div", { class: "fe-field" }, el("label", { class: "fe-label" }, "Dialogue Text (GBA 2-line width)"), el("textarea", { class: "fe-textarea", rows: "3" }, cur.text)),
      el("div", { class: "fe-label" }, "Compiled Bytecode Preview"),
      el("pre", { class: "mockup-code" }, `TEXTSTART\nTEXTSHOW 0x0903 ; ch01_opening\nTEXTEND\nREMA`),
    );
  };
  renderAll();

  return el(
    "div",
    { class: "mockup-3pane" },
    // Left rail: scripts + insert palette
    feWindow("Scripts & Insert", [
      el(
        "div",
        { class: "showcase-col" },
        el("div", { class: "fe-label" }, "Chapter Scripts"),
        feButton("opening (6 steps)", { variant: "primary" }),
        feButton("ambush (4 steps)"),
        feButton("victory (2 steps)"),
        feButton("+ New Script", { variant: "gold", onClick: () => showToast("Created script 'mid_boss'") }),
        el("div", { class: "fe-label", style: "margin-top: 8px;" }, "Add Step"),
        el(
          "div",
          { class: "showcase-row", style: "gap: 6px;" },
          ...["SAY", "MOVE", "EMOTE", "CAMERA", "LOAD1", "FLAG", "BGM", "CHOICE", "ASMC"].map((op) =>
            feButton(`+ ${op}`, { variant: "icon", onClick: () => showToast(`Inserted ${op} step`) }),
          ),
        ),
      ),
    ]),
    // Center: GBA stage + timeline
    el(
      "div",
      { class: "showcase-col" },
      feWindow("Live GBA Stage Preview (240×160)", [
        el("div", { class: "showcase-row", style: "justify-content: space-between; margin-bottom: 10px;" }, stageEmote, el("div", { class: "showcase-row", style: "gap: 6px;" }, feButton("⏮", { variant: "icon" }), feButton("▶ Play", { variant: "success" }), feButton("⏭", { variant: "icon" }))),
        el(
          "div",
          { class: "fe-dialogue-stage" },
          el("div", { class: "fe-dialogue-bubble" }, stageText),
          el(
            "div",
            { class: "fe-dialogue-cast" },
            el("div", { class: "fe-dialogue__portrait" }, "80×72\nSETH"),
            el("div", { class: "fe-dialogue__portrait", style: "opacity: 0.55;" }, "80×72\nEIRIKA"),
          ),
        ),
      ]),
      feWindow("Timeline (Click any step to preview)", [timelineHost]),
    ),
    // Right: step properties
    feWindow("Step Properties", [propsHost]),
  );
}

/* ==========================================================================
   4. ITEM EDITOR MOCKUP
   ========================================================================== */
export function renderItemEditor(): HTMLElement {
  const items = [
    { id: "0x01", name: "Iron Sword", kind: "Sword", status: "VANILLA" as const, mt: 5, hit: 90, crit: 0, wt: 5, uses: 46, split: 0, counter: true, aoe: "Single" },
    { id: "0x09", name: "Rapier", kind: "Sword", status: "EDITED" as const, mt: 8, hit: 95, crit: 10, wt: 5, uses: 40, split: 0, counter: true, aoe: "Single" },
    { id: "0xBD", name: "Ember Halberd", kind: "Lance", status: "NEW" as const, mt: 11, hit: 80, crit: 5, wt: 10, uses: 25, split: 50, counter: true, aoe: "Cleave (3)" },
    { id: "0xBE", name: "Gale Fragment", kind: "Saphryn", status: "NEW" as const, mt: 0, hit: 100, crit: 0, wt: 2, uses: 10, split: 0, counter: false, aoe: "Single" },
    { id: "0xBF", name: "Flintlock Carbine", kind: "Rankless", status: "NEW" as const, mt: 9, hit: 75, crit: 15, wt: 8, uses: 20, split: 30, counter: false, aoe: "Line (2)" },
  ];

  let selIdx = 2;
  const listHost = el("div", { class: "showcase-col", style: "gap: 6px;" });
  const detailHost = el("div", { class: "showcase-col" });

  const renderAll = () => {
    const it = items[selIdx];
    listHost.replaceChildren(
      ...items.map((row, idx) =>
        el(
          "div",
          {
            class: idx === selIdx ? "fe-unit-card is-selected" : "fe-unit-card",
            style: "grid-template-columns: 36px 1fr auto;",
            onClick: () => {
              selIdx = idx;
              renderAll();
            },
          },
          el("div", { class: "fe-unit-card__sprite" }, row.id),
          el("div", {}, el("strong", {}, row.name), el("div", { style: "font-size: 12px; color: var(--fe-text-dim);" }, row.kind)),
          feBadge(row.status, row.status === "NEW" ? "saphryn" : row.status === "EDITED" ? "gold" : "flag"),
        ),
      ),
    );

    const splitBadge = feBadge(`${100 - it.split}% PHYS / ${it.split}% FIRE`, "enemy");
    detailHost.replaceChildren(
      el(
        "div",
        { class: "showcase-row", style: "justify-content: space-between;" },
        el("div", { class: "showcase-row" }, el("div", { class: "fe-unit-card__sprite" }, "16×16"), el("strong", { style: "font-family: var(--fe-font-hud); font-size: 15px; color: var(--fe-gold-bright);" }, `${it.name} (${it.id})`), feBadge(it.status, it.status === "NEW" ? "saphryn" : it.status === "EDITED" ? "gold" : "flag")),
        el(
          "div",
          { class: "showcase-row" },
          it.status === "EDITED"
            ? feButton("Reset to Vanilla", { onClick: () => showToast(`Reset ${it.name} to vanilla FE8 stats`) })
            : feButton("Delete Item", {
                variant: "danger",
                disabled: it.status === "VANILLA",
                onClick: () => showConfirmModal("Delete Net-New Item?", [el("p", { style: "margin: 0;" }, `Delete ${it.name} (${it.id})?`)], { onOkay: () => showToast(`Deleted ${it.name}`, "danger") }),
              }),
        ),
      ),
      el(
        "div",
        { style: "display: grid; grid-template-columns: repeat(auto-fit, minmax(130px, 1fr)); gap: 10px;" },
        el("div", { class: "fe-field" }, el("label", { class: "fe-label" }, "Name"), el("input", { class: "fe-input", value: it.name })),
        el(
          "div",
          { class: "fe-field" },
          el("label", { class: "fe-label" }, "Weapon Type"),
          el(
            "select",
            { class: "fe-select" },
            ...["Sword", "Lance", "Axe", "Bow", "Rankless (Custom)", "Saphryn Fragment"].map((k) => el("option", { selected: k.startsWith(it.kind) }, k)),
          ),
        ),
        el("div", { class: "fe-field" }, el("label", { class: "fe-label" }, "Might"), el("input", { class: "fe-input", type: "number", value: String(it.mt) })),
        el("div", { class: "fe-field" }, el("label", { class: "fe-label" }, "Hit"), el("input", { class: "fe-input", type: "number", value: String(it.hit) })),
        el("div", { class: "fe-field" }, el("label", { class: "fe-label" }, "Crit"), el("input", { class: "fe-input", type: "number", value: String(it.crit) })),
        el("div", { class: "fe-field" }, el("label", { class: "fe-label" }, "Weight / Uses"), el("input", { class: "fe-input", value: `${it.wt} / ${it.uses}` })),
      ),
      feWindow(
        "Custom Mechanics Profile",
        [
          el(
            "div",
            { class: "showcase-col" },
            el(
              "div",
              { class: "showcase-row" },
              el("label", { class: "fe-check-row" }, el("input", { type: "checkbox", checked: it.counter }), "Counter-Eligible Weapon"),
              el("label", { class: "fe-check-row" }, el("input", { type: "checkbox", checked: it.kind === "Rankless" }), "Skip Rank & WExp"),
            ),
            el(
              "div",
              { style: "display: grid; grid-template-columns: 1fr 1fr; gap: 10px;" },
              el(
                "div",
                { class: "fe-field" },
                el("label", { class: "fe-label" }, "Target / AoE Pattern"),
                el("select", { class: "fe-select" }, ...["Single", "Line (2)", "Cleave (3)", "Cross"].map((p) => el("option", { selected: p === it.aoe }, p))),
              ),
              el(
                "div",
                { class: "fe-field" },
                el("label", { class: "fe-label" }, "Elemental Type (vs. Affinity)"),
                el("select", { class: "fe-select" }, el("option", {}, "Fire"), el("option", {}, "Thunder"), el("option", {}, "Ice"), el("option", {}, "Light"), el("option", {}, "Dark")),
              ),
            ),
            el(
              "div",
              { class: "fe-field" },
              el("div", { class: "showcase-row", style: "justify-content: space-between;" }, el("label", { class: "fe-label" }, "Damage Split Ratio"), splitBadge),
              el("input", {
                class: "fe-range",
                type: "range",
                min: "0",
                max: "100",
                step: "10",
                value: String(it.split),
                onInput: (e) => {
                  const v = Number((e.target as HTMLInputElement).value);
                  splitBadge.textContent = `${100 - v}% PHYS / ${v}% FIRE`;
                },
              }),
            ),
          ),
        ],
        "inset",
      ),
      el(
        "div",
        { class: "fe-helpbox", style: "max-width: 100%;" },
        el("div", { class: "fe-helpbox__header" }, `IN-GAME R-INFO PREVIEW — ${it.name.toUpperCase()}`),
        el("div", { class: "showcase-col", style: "gap: 4px;" }, feStatBar("MT", it.mt, 20, "gold"), feStatBar("HIT", it.hit, 100, "hp")),
        el("div", { style: "font-size: 14px; margin-top: 6px;" }, `Deals ${100 - it.split}% Physical / ${it.split}% Fire (${it.aoe}). ${it.counter ? "Allows retaliation." : "Cannot counter-attack."}`),
      ),
    );
  };
  renderAll();

  return el(
    "div",
    { class: "mockup-2pane" },
    feWindow("Item Catalog (67 Free IDs)", [
      el(
        "div",
        { class: "showcase-col" },
        el("input", { class: "fe-input", placeholder: "Search 188 vanilla + new..." }),
        el("div", { class: "showcase-row", style: "gap: 4px;" }, feBadge("ALL", "player"), feBadge("EDITED", "gold"), feBadge("NEW", "saphryn"), feBadge("SAPHRYN", "flag")),
        feButton("+ New Item (0xC0)", { variant: "gold", onClick: () => showToast("Allocated free ID 0xC0", "success") }),
        listHost,
      ),
    ]),
    feWindow("Item Inspector", [detailHost]),
  );
}
