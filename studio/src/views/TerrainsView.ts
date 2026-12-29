/**
 * Terrains & Tilesets: terrain stats and movement costs, metatile -> terrain
 * painting and custom auto-tile brushes. Every change is saved immediately.
 */
import { api, assetUrl, TerrainOverride, TileAnimDoc, TileAnimFrames, TileAnimList, TerrainsData, TerrainStats, TilesetConfig, TilesetGraphics, TilesetInfo, TilesetPalette, TilesetSheet } from "../api";
import { Brush, EAST, neighbourMask, NORTH, SOUTH, WEST } from "../autotile";
import { drawMetatile, dropImages, loadImage, terrainColour } from "../components/MapCanvas";
import { feTilesetPicker } from "../components/TilesetPicker";
import { Child, el, feBadge, feButton, feWindow, showConfirmModal, showToast } from "../ui/components";
import { loadViewState, saveViewState } from "../ui/persist";

type Tileset = TilesetInfo & { terrain: number[] };

interface TilesetData {
  id: number;
  config: TilesetConfig;
  brushes: Brush[];
  graphics: TilesetGraphics;
}

/** UI state that survives switching tabs. */
const ui = {
  tab: "terrains" as "terrains" | "tilesets" | "palettes",
  terrain: 1,
  tileset: 1,
  paint: 1,
  zoom: 2,
  grid: true,
  overlay: true,
  brush: "",
  bank: 0,
  /** Selected entry of the Animated Tiles section and the preview bank of vanilla ones. */
  anim: "",
  animBank: {} as Record<number, number>,
  swatch: 1,
  rampStart: 1,
  rampEnd: 4,
  scope: "all" as "all" | "bank",
  hue: 0,
  sat: 0,
  bright: 0,
};

function hexToRgb(hexColor: string): [number, number, number] {
  return [parseInt(hexColor.slice(1, 3), 16), parseInt(hexColor.slice(3, 5), 16), parseInt(hexColor.slice(5, 7), 16)];
}

function rgbToHex(r: number, g: number, b: number): string {
  const snap = (v: number) => Math.round((Math.max(0, Math.min(255, Math.round(v))) >> 3) * 255 / 31);
  return `#${[snap(r), snap(g), snap(b)].map((c) => c.toString(16).padStart(2, "0")).join("")}`;
}

function shiftColor(hexColor: string, hueDeg: number, satDelta: number, brightDelta: number): string {
  const [r0, g0, b0] = hexToRgb(hexColor).map((v) => v / 255);
  const max = Math.max(r0, g0, b0);
  const min = Math.min(r0, g0, b0);
  const d = max - min;
  let h = 0;
  const l = (max + min) / 2;
  let s = d === 0 ? 0 : d / (1 - Math.abs(2 * l - 1));
  if (d !== 0) {
    if (max === r0) h = ((g0 - b0) / d + (g0 < b0 ? 6 : 0)) * 60;
    else if (max === g0) h = ((b0 - r0) / d + 2) * 60;
    else h = ((r0 - g0) / d + 4) * 60;
  }
  h = (h + hueDeg + 360) % 360;
  s = Math.max(0, Math.min(1, s + satDelta / 100));
  const l2 = Math.max(0, Math.min(1, l + brightDelta / 100));
  const c = (1 - Math.abs(2 * l2 - 1)) * s;
  const x = c * (1 - Math.abs(((h / 60) % 2) - 1));
  const m = l2 - c / 2;
  const [r1, g1, b1] =
    h < 60 ? [c, x, 0] : h < 120 ? [x, c, 0] : h < 180 ? [0, c, x] : h < 240 ? [0, x, c] : h < 300 ? [x, 0, c] : [c, 0, x];
  return rgbToHex((r1 + m) * 255, (g1 + m) * 255, (b1 + m) * 255);
}

const PALETTE_PRESETS: Array<{ label: string; hue: number; sat: number; bright: number }> = [
  { label: "Night", hue: 20, sat: -15, bright: -24 },
  { label: "Sunset", hue: -28, sat: 20, bright: -4 },
  { label: "Autumn", hue: -48, sat: 12, bright: -6 },
  { label: "Snow", hue: 15, sat: -55, bright: 22 },
  { label: "Volcanic", hue: -85, sat: 25, bright: -14 },
  { label: "Sepia", hue: -35, sat: -60, bright: -8 },
];

let saves: Promise<unknown> = Promise.resolve();

/** Resolves once every pending save has finished (the Map Editor waits for it). */
export const terrainsSaved = (): Promise<unknown> => saves;

const fail = (error: unknown) => showToast(error instanceof Error ? error.message : String(error), "danger");
const hex = (id: number) => `0x${id.toString(16).toUpperCase().padStart(2, "0")}`;
const note = (text: string) => el("div", { style: "font-size: 12px; color: var(--fe-text-dim);" }, text);
const row = (...children: Child[]) => el("div", { class: "showcase-row", style: "gap: 6px;" }, ...children);
const field = (label: string, control: Node) =>
  el("div", { class: "fe-field" }, el("label", { class: "fe-label" }, label), control);
const tabButton = (label: string, active: boolean, onClick: () => void) =>
  el("button", { type: "button", class: active ? "fe-tab is-active" : "fe-tab", onClick }, label);
const swatch = (id: number) =>
  el("span", { class: "fe-terrain-swatch", style: `background: ${terrainColour(id)};` });

function select(options: Array<[string, string]>, value: string, onChange: (value: string) => void): HTMLSelectElement {
  const node = el(
    "select",
    { class: "fe-select", onChange: () => onChange(node.value) },
    ...options.map(([v, label]) => el("option", { value: v }, label)),
  );
  node.value = value;
  return node;
}

function textInput(value: string | number, onChange: (value: string) => void, type = "text"): HTMLInputElement {
  const node = el("input", { class: "fe-input", type, onChange: () => onChange(node.value) });
  node.value = String(value);
  return node;
}

export function renderTerrains(slug: string | null, ready: Promise<unknown>): HTMLElement {
  const root = el("div", { class: "fe-terrains" }, feWindow("Terrains & Tilesets", [note("Loading…")]));
  const show = (text: string) => root.replaceChildren(feWindow("Terrains & Tilesets", [note(text)]));
  void (async () => {
    await ready;
    if (!slug) return show("Open a project in Project Select first.");
    await saves;
    const [terrains, tilesets] = await Promise.all([api.getTerrains(slug), api.getProjectTilesets(slug)]);
    mount(root, slug, terrains, tilesets);
  })().catch((error) => show(`Could not load terrains: ${error instanceof Error ? error.message : error}`));
  return root;
}

function mount(root: HTMLElement, slug: string, data: TerrainsData, tilesets: Tileset[]): void {
  Object.assign(ui, loadViewState(slug, "terrains", { ...ui }));
  let current: TilesetData | null = null;
  let currentPalette: TilesetPalette | null = null;
  let animList: TileAnimList | null = null;
  let animFrames: { key: string; data: TileAnimFrames } | null = null;
  let animLoading = "";
  let copiedBank: string[] | null = null;
  let paletteRev = Date.now();
  /** Brush slot (N/E/S/W mask) that the next sheet click fills; null paints terrain. */
  let slot: number | null = null;

  const newIds = () =>
    Object.keys(data.terrains)
      .map(Number)
      .filter((id) => id >= data.firstNewId)
      .sort((a, b) => a - b);
  const allIds = () => [...data.vanilla.map((t) => t.id), ...newIds()];
  const blank = (): TerrainStats => ({
    name: "New Terrain",
    def: 0,
    avo: 0,
    res: 0,
    costs: Object.fromEntries(data.groups.map((g) => [g.id, 1])),
  });
  /** Effective values: vanilla (or defaults for a new id) with the project's overrides. */
  const stats = (id: number): TerrainStats => {
    const base: TerrainStats = data.vanilla[id] ?? blank();
    const own = data.terrains[id];
    return { ...base, ...own, costs: { ...base.costs, ...own?.costs } };
  };
  const terrainName = (id: number) => (data.terrains[id]?.name ?? data.vanilla[id]?.label ?? `Terrain ${id}`);
  const terrainOptions = (): Array<[string, string]> => allIds().map((id) => [String(id), `${hex(id)} ${terrainName(id)}`]);

  /** Run a save after the earlier ones, then redraw from what the server stored. */
  const queue = (work: () => Promise<void>) => {
    saves = saves
      .then(work)
      .catch(fail)
      .then(() => {
        if (root.isConnected) render();
      });
  };

  // ---------- Terrains tab ----------

  const putTerrains = (change: (terrains: TerrainsData["terrains"]) => void) =>
    queue(async () => {
      const next = structuredClone(data.terrains);
      change(next);
      data = await api.putTerrains(slug, next);
    });

  const edit = (id: number, patch: TerrainOverride) =>
    putTerrains((terrains) => {
      const own = terrains[id] ?? {};
      terrains[id] = { ...own, ...patch, ...(patch.costs ? { costs: { ...own.costs, ...patch.costs } } : {}) };
    });

  const addTerrain = () => {
    let id = data.firstNewId;
    while (data.terrains[id]) id++;
    if (id > data.maxId) return showToast("No free terrain ids left", "danger");
    ui.terrain = id;
    putTerrains((terrains) => (terrains[id] = { ...blank(), name: `Terrain ${hex(id)}`, base: 1 }));
  };

  const terrainForm = (): Child[] => {
    const id = ui.terrain;
    const isNew = id >= data.firstNewId;
    const own = data.terrains[id];
    const value = stats(id);
    const number = (label: string, key: "def" | "avo" | "res") =>
      field(
        label,
        textInput(value[key], (v) => edit(id, { [key]: Math.max(-100, Math.min(100, Math.round(Number(v)) || 0)) }), "number"),
      );
    const cost = (group: { id: string; label: string }) => {
      const now = value.costs[group.id];
      const options: Array<[string, string]> = [["-1", "Impassable"]];
      for (let c = 1; c <= 15; c++) options.push([String(c), String(c)]);
      if (!options.some(([v]) => v === String(now))) options.push([String(now), String(now)]);
      return field(group.label, select(options, String(now), (v) => edit(id, { costs: { [group.id]: Number(v) } })));
    };
    const reset = () =>
      putTerrains((terrains) => {
        delete terrains[id];
      });
    const remove = () =>
      showConfirmModal("Delete Terrain?", [el("p", {}, `Delete ${hex(id)} ${terrainName(id)}?`)], {
        onOkay: () => {
          ui.terrain = 1;
          if (ui.paint === id) ui.paint = 1;
          reset();
        },
      });
    return [
      row(swatch(id), el("strong", {}, `${hex(id)} ${terrainName(id)}`), feBadge(isNew ? "NEW" : own ? "EDITED" : "VANILLA", isNew ? "saphryn" : own ? "gold" : "flag")),
      field(
        "Name (in-game HUD)",
        textInput(value.name, (v) => {
          if (v.trim()) edit(id, { name: v.trim() });
          else render();
        }),
      ),
      el("div", { class: "fe-terrain-fields" }, number("Defense", "def"), number("Avoid", "avo"), number("Resistance", "res")),
      el("div", { class: "fe-label" }, "Movement cost"),
      el("div", { class: "fe-terrain-fields" }, ...data.groups.map(cost)),
      isNew
        ? field(
            "Battle background like",
            select(
              data.vanilla.map((t) => [String(t.id), `${hex(t.id)} ${t.label}`]),
              String(own?.base ?? 1),
              (v) => edit(id, { base: Number(v) }),
            ),
          )
        : null,
      isNew
        ? row(feButton("Delete Terrain", { variant: "danger", onClick: remove }))
        : row(feButton("Reset to Vanilla", { disabled: !own, onClick: reset })),
      note("Fliers never get terrain bonuses. A changed cost applies in all weathers."),
      note("Stats and costs compile into MyHack.gba; super-sacred-stones uses its own built-in tables."),
    ];
  };

  const terrainsTab = () => {
    const list = el(
      "div",
      { class: "fe-terrain-list" },
      ...allIds().map((id) =>
        el(
          "button",
          {
            type: "button",
            class: id === ui.terrain ? "fe-terrain-item is-selected" : "fe-terrain-item",
            onClick: () => {
              ui.terrain = id;
              render();
            },
          },
          swatch(id),
          el("span", {}, `${hex(id)} ${terrainName(id)}`),
          id >= data.firstNewId ? feBadge("NEW", "saphryn") : data.terrains[id] ? feBadge("EDITED") : null,
        ),
      ),
    );
    const scroll = root.querySelector(".fe-terrain-list")?.scrollTop ?? 0;
    queueMicrotask(() => (list.scrollTop = scroll));
    return el(
      "div",
      { class: "fe-terrains-grid" },
      feWindow("Terrains", [feButton("+ New Terrain", { variant: "gold", onClick: addTerrain }), list]),
      feWindow("Terrain", terrainForm()),
    );
  };

  // ---------- Tilesets tab ----------

  const tileset = () => tilesets.find((t) => t.id === ui.tileset) ?? tilesets[0];

  const loadTileset = async () => {
    const { id } = tileset();
    const [config, brushes, graphics] = await Promise.all([
      api.getTilesetConfig(slug, id),
      api.getBrushes(slug, id),
      api.getTilesetGraphics(slug, id),
    ]);
    current = { id, config, brushes, graphics };
  };

  /**
   * Queue a change to the tileset being edited now (the user may pick another
   * before the save runs). `change` sees what earlier saves left on the server.
   */
  const saveConfig = (change: (config: TilesetConfig) => Partial<Pick<TilesetConfig, "terrain" | "brushes">>) => {
    const { id } = tileset();
    queue(async () => {
      try {
        const config = await api.getTilesetConfig(slug, id);
        await api.putTilesetConfig(slug, id, { ...config, ...change(config) });
      } finally {
        tilesets = await api.getProjectTilesets(slug);
        if (tileset().id === id) await loadTileset();
      }
    });
  };

  /** Save the metatiles painted in one stroke. */
  const saveTerrain = (painted: Map<number, number>) => {
    if (!painted.size) return;
    saveConfig(({ terrain }) => ({ terrain: { ...terrain, ...Object.fromEntries(painted) } }));
  };

  const selectedBrush = () => current!.brushes.find((b) => b.id === ui.brush) ?? current!.brushes[0];

  /**
   * Apply `change` to the latest copy of `brush` and store it as a custom brush
   * (customising a vanilla one keeps its id).
   */
  const saveBrush = (brush: Brush, change: (brush: Brush) => Partial<Brush> = () => ({})) =>
    saveConfig(({ brushes }) => {
      const list = [...brushes];
      const at = list.findIndex((b) => b.id === brush.id);
      const latest = list[at] ?? brush;
      // The brushes endpoint adds "source" and "sampled"; a stored brush has only these fields.
      const { id, name, paints, joins, tiles } = { ...latest, ...change(latest) };
      list.splice(at < 0 ? list.length : at, at < 0 ? 0 : 1, { id, name, paints, joins, tiles });
      return { brushes: list };
    });

  const sheetCanvas = () => {
    const active = tileset();
    const image = loadImage(assetUrl.tileset(active.id, slug, paletteRev));
    const cell = 16 * ui.zoom;
    const size = 32 * cell;
    const canvas = el("canvas", { class: "fe-sprite fe-sheet", width: String(size), height: String(size) });
    const context = canvas.getContext("2d")!;
    const painted = new Map<number, number>();
    const terrainAt = (metatile: number) => painted.get(metatile) ?? active.terrain[metatile];

    const drawCell = (metatile: number) => {
      const x = (metatile % 32) * cell;
      const y = Math.floor(metatile / 32) * cell;
      drawMetatile(context, image, metatile * 4, x, y, cell);
      const id = terrainAt(metatile);
      if (ui.overlay) {
        context.fillStyle = terrainColour(id);
        context.fillRect(x, y, cell, cell);
        if (ui.zoom > 1) {
          context.font = `${4 * ui.zoom + 2}px monospace`;
          context.fillStyle = "#000000";
          context.fillText(id.toString(16).toUpperCase().padStart(2, "0"), x + 3, y + cell - 3);
          context.fillStyle = "#ffffff";
          context.fillText(id.toString(16).toUpperCase().padStart(2, "0"), x + 2, y + cell - 4);
        }
      }
      if (ui.grid) {
        context.strokeStyle = "rgba(255, 255, 255, 0.3)";
        context.strokeRect(x + 0.5, y + 0.5, cell, cell);
      }
    };
    const drawAll = () => {
      for (let m = 0; m < 1024; m++) drawCell(m);
    };
    if (image.complete && image.naturalWidth) drawAll();
    else image.addEventListener("load", drawAll, { once: true });

    const status = note("Click or drag to paint; right-click picks the terrain under the cursor.");
    const metatileAt = (e: PointerEvent) => {
      const x = Math.floor(e.offsetX / cell);
      const y = Math.floor(e.offsetY / cell);
      return x >= 0 && y >= 0 && x < 32 && y < 32 ? y * 32 + x : null;
    };
    let painting = false;
    const paint = (metatile: number) => {
      if (terrainAt(metatile) === ui.paint) return;
      painted.set(metatile, ui.paint);
      drawCell(metatile);
    };
    canvas.addEventListener("contextmenu", (e) => e.preventDefault());
    canvas.addEventListener("pointerdown", (e) => {
      const metatile = metatileAt(e);
      if (metatile === null) return;
      if (e.button === 2) {
        ui.paint = terrainAt(metatile);
        slot = null;
        render();
      } else if (e.button !== 0) {
        return;
      } else if (slot !== null) {
        const filled = slot;
        slot = null;
        saveBrush(selectedBrush(), ({ tiles }) => ({ tiles: tiles.map((t, i) => (i === filled ? metatile * 4 : t)) }));
      } else {
        painting = true;
        canvas.setPointerCapture(e.pointerId);
        paint(metatile);
      }
    });
    canvas.addEventListener("pointermove", (e) => {
      const metatile = metatileAt(e);
      if (metatile === null) return;
      if (painting) paint(metatile);
      const id = terrainAt(metatile);
      status.textContent = `Metatile ${metatile} (tile ${metatile * 4})  |  ${hex(id)} ${terrainName(id)}`;
    });
    const end = () => {
      if (!painting) return;
      painting = false;
      saveTerrain(new Map(painted));
    };
    canvas.addEventListener("pointerup", end);
    canvas.addEventListener("pointercancel", end);

    const scroller = el("div", { class: "fe-sheet-scroll fe-terrain-sheet" }, canvas);
    const old = root.querySelector(".fe-terrain-sheet");
    const [left, top] = [old?.scrollLeft ?? 0, old?.scrollTop ?? 0];
    queueMicrotask(() => scroller.scrollTo(left, top));
    return [scroller, status];
  };

  const metatile = (tile: number, size = 32) => {
    const image = loadImage(assetUrl.tileset(tileset().id, slug, paletteRev));
    const canvas = el("canvas", { class: "fe-sprite", width: String(size), height: String(size) });
    const draw = () => drawMetatile(canvas.getContext("2d")!, image, tile, 0, 0, size);
    if (image.complete && image.naturalWidth) draw();
    else image.addEventListener("load", draw, { once: true });
    return canvas;
  };

  /** A sample shape tiled with the brush, resolved exactly like the Map Editor does. */
  const brushSample = (brush: Brush) => {
    const shape = ["..#....", ".#####.", "..#..#.", "..####.", "..#...."];
    const terrain = tileset().terrain;
    const inside = brush.paints[0];
    // -1 marks open ground: no brush joins it.
    const grid = { width: 7, height: 5, tiles: shape.join("").split("").map((c) => (c === "#" ? 1 : 0)) };
    const kind = (cell: number) => (cell ? inside : -1);
    const probe = { ...brush, joins: [...brush.joins, inside] };
    return el(
      "div",
      { class: "fe-brush-sample" },
      ...grid.tiles.map((filled, at) => {
        if (!filled) {
          const open = terrain.findIndex((t, i) => i > 0 && t === 1);
          return metatile(Math.max(0, open) * 4);
        }
        return metatile(brush.tiles[neighbourMask(grid, at % 7, Math.floor(at / 7), probe, kind)]);
      }),
    );
  };

  const newBrush = () => {
    let n = 1;
    while (current!.brushes.some((b) => b.id === `custom_${n}`)) n++;
    const found = tileset().terrain.indexOf(ui.paint);
    ui.brush = `custom_${n}`;
    saveBrush({
      id: ui.brush,
      name: `${terrainName(ui.paint)} ${n}`.slice(0, 24),
      paints: [ui.paint],
      joins: [ui.paint],
      tiles: Array<number>(16).fill(Math.max(0, found) * 4),
    });
  };

  const terrainList = (label: string, brush: Brush, key: "paints" | "joins") =>
    field(
      label,
      el(
        "div",
        { class: "showcase-col", style: "gap: 4px;" },
        row(
          ...brush[key].map((id) =>
            feButton(`${terrainName(id)} ✕`, {
              variant: "icon",
              title: `Remove ${hex(id)}`,
              disabled: brush[key].length === 1,
              onClick: () => saveBrush(brush, (b) => ({ [key]: b[key].filter((other) => other !== id) })),
            }),
          ),
        ),
        select([["", "+ Add terrain…"], ...terrainOptions()], "", (v) => {
          if (v) saveBrush(brush, (b) => ({ [key]: [...new Set([...b[key], Number(v)])] }));
        }),
      ),
    );

  const brushPanel = (): Child[] => {
    const brush = selectedBrush();
    const header: Child[] = [
      row(
        ...current!.brushes.map((b) =>
          tabButton(b.source === "project" ? `${b.name} ★` : b.name, b.id === brush?.id, () => {
            ui.brush = b.id;
            slot = null;
            render();
          }),
        ),
      ),
      feButton("+ New Brush", { variant: "gold", onClick: newBrush }),
    ];
    if (!brush) return [...header, note("This tileset has no brushes yet.")];
    const custom = brush.source === "project";
    const stray = brush.tiles.filter((t) => !brush.paints.includes(tileset().terrain[t >> 2])).length;
    const sides: Array<[number, string]> = [[NORTH, "N"], [EAST, "E"], [SOUTH, "S"], [WEST, "W"]];
    const slots = el(
      "div",
      { class: "fe-brush-slots" },
      ...brush.tiles.map((tile, mask) => {
        const joined = sides.filter(([bit]) => mask & bit).map(([, name]) => name).join("") || "none";
        return el(
          "button",
          {
            type: "button",
            class: slot === mask ? "fe-brush-slot is-selected" : "fe-brush-slot",
            title: `Joined sides: ${joined}. Click, then click a metatile in the sheet.`,
            onClick: () => {
              slot = slot === mask ? null : mask;
              render();
            },
          },
          metatile(tile),
          el("span", {}, joined),
        );
      }),
    );
    return [
      ...header,
      field(
        "Brush name",
        textInput(brush.name, (v) => {
          if (v.trim()) saveBrush(brush, () => ({ name: v.trim().slice(0, 24) }));
          else render();
        }),
      ),
      terrainList("Paints (owns) terrain", brush, "paints"),
      terrainList("Joins to terrain", brush, "joins"),
      el("div", { class: "fe-label" }, "16 tiles by joined sides"),
      slots,
      slot === null ? null : note("Now click a metatile in the sheet."),
      stray ? el("div", { class: "fe-warning" }, `${stray} tile(s) have a terrain this brush does not paint, so painting will not connect them. Assign their terrain or add it to Paints.`) : null,
      el("div", { class: "fe-label" }, "Preview"),
      brushSample(brush),
      custom
        ? feButton("Reset / Delete Custom Brush", {
            variant: "danger",
            onClick: () =>
              showConfirmModal("Remove Custom Brush?", [el("p", {}, `Remove "${brush.name}"? A vanilla brush returns to its original tiles.`)], {
                onOkay: () => saveConfig(({ brushes }) => ({ brushes: brushes.filter((b) => b.id !== brush.id) })),
              }),
          })
        : note("Vanilla brush: editing it saves a custom copy (★) for this tileset."),
    ];
  };

  // ---------- Tileset graphics (Aseprite) ----------

  const tilesetName = (t: Tileset) => t.name ?? `Tileset ${t.id}`;

  /** Re-read tileset images and data, then show tileset `id`. */
  const reloadTileset = async (id: number) => {
    tilesets = await api.getProjectTilesets(slug);
    paletteRev = Date.now();
    dropImages(`/api/projects/${encodeURIComponent(slug)}/tilesets/`);
    ui.tileset = id;
    current = null;
    animList = null;
  };

  /** Run a graphics change after the pending saves, then reload. `work` returns the tileset to show. */
  const graphicsTask = (work: () => Promise<number>) =>
    queue(async () => {
      let id = tileset().id;
      try {
        id = await work();
      } finally {
        await reloadTileset(id);
      }
    });

  const editSheet = (sheet: TilesetSheet, editor: "aseprite" | "paintdotnet") => {
    const { id } = tileset();
    graphicsTask(async () => {
      const { file } = await api.exportTilesetSheet(slug, id, sheet);
      const opened = await api.openAssetInAseprite(slug, file, editor);
      const pal = opened.palette ? ` (palette "${opened.palette}" synced)` : "";
      showToast(`Opened ${file} in ${opened.editor}${pal} — save it, then Reload Tileset`, "success");
      return id;
    });
  };

  const cloneModal = () => {
    const source = tileset();
    const name = el("input", { class: "fe-input" });
    name.value = `${tilesetName(source)} Copy`;
    showConfirmModal("Clone to New Tileset", [field("Name", name)], {
      onOkay: () =>
        graphicsTask(async () => {
          const made = await api.cloneTileset(slug, source.id, name.value);
          ui.brush = "";
          slot = null;
          showToast(`Created ${made.name} (tileset ${made.id})`, "success");
          return made.id;
        }),
    });
  };

  const renameModal = (graphics: TilesetGraphics) => {
    const name = el("input", { class: "fe-input" });
    name.value = graphics.name;
    showConfirmModal("Rename Tileset", [field("Name", name)], {
      onOkay: () =>
        graphicsTask(async () => {
          await api.putTilesetGraphics(slug, graphics.id, { name: name.value });
          return graphics.id;
        }),
    });
  };

  const graphicsPanel = (graphics: TilesetGraphics): HTMLElement => {
    const { id, custom, files } = graphics;
    const edited = Object.values(files).some(Boolean);
    const shared = graphics.shared.obj1 ?? [];
    return feWindow("Tileset Graphics", [
      row(
        feButton("+ Clone to New Tileset", { variant: "success", onClick: cloneModal }),
        el("span", { class: "fe-label" }, "obj1:"),
        feButton("Aseprite", { variant: "primary", onClick: () => editSheet("obj1", "aseprite") }),
        feButton("Paint.NET", { variant: "primary", onClick: () => editSheet("obj1", "paintdotnet") }),
        ...("obj2" in files
          ? [
              el("span", { class: "fe-label" }, "obj2:"),
              feButton("Aseprite", { variant: "primary", onClick: () => editSheet("obj2", "aseprite") }),
              feButton("Paint.NET", { variant: "primary", onClick: () => editSheet("obj2", "paintdotnet") }),
            ]
          : []),
        el("span", { class: "fe-label" }, "Preview Bank"),
        select(
          Array.from({ length: 10 }, (_, i): [string, string] => [String(i), String(i)]),
          String(graphics.previewBank),
          (v) =>
            graphicsTask(async () => {
              await api.putTilesetGraphics(slug, id, { previewBank: Number(v) });
              return id;
            }),
        ),
        feButton("Reload Tileset", { onClick: () => graphicsTask(async () => id) }),
        custom ? feButton("Rename", { onClick: () => renameModal(graphics) }) : null,
        feButton(custom ? "Delete" : "Reset Graphics", {
          variant: "danger",
          disabled: !custom && !edited,
          onClick: () =>
            showConfirmModal(
              custom ? "Delete Custom Tileset?" : "Reset Tileset Graphics?",
              [el("p", {}, custom ? `Delete ${graphics.name} and its sheets?` : `Restore the vanilla graphics of tileset ${id}? Your PNG edits are removed.`)],
              {
                onOkay: () =>
                  graphicsTask(async () => {
                    await api.deleteTilesetGraphics(slug, id);
                    return custom ? graphics.sourceTilesetId : id;
                  }),
              },
            ),
        }),
      ),
      graphics.error ? el("span", { class: "fe-warning" }, graphics.error) : null,
      custom
        ? note(`A copy of tileset ${graphics.sourceTilesetId}: edits here never change vanilla chapters.`)
        : shared.length
          ? note(`Editing obj1 also changes tileset ${shared.join(", ")}. Clone first to keep them as they are.`)
          : null,
      note("Keep sheets 256×256 and indexed. Animated tiles (0x100–0x17F, rows 9–12) are overwritten in game by the tile animation."),
    ]);
  };

  const chooseTileset = () => {
    let chosen = tileset().id;
    const picker = feTilesetPicker({ slug, tilesets, selectedId: chosen, onSelect: (t) => (chosen = t.id) });
    showConfirmModal("Choose Tileset", [picker], {
      size: "large",
      onOkay: () => {
        ui.tileset = chosen;
        ui.brush = "";
        slot = null;
        current = null;
        render();
      },
    });
  };

  const tilesetsTab = () => {
    if (current?.id !== tileset().id) {
      void loadTileset().then(() => root.isConnected && render(), fail);
      return feWindow("Tileset", [note("Loading…")]);
    }
    const { config } = current;
    const toggle = (label: string, key: "grid" | "overlay") =>
      el(
        "label",
        { class: "fe-check-row" },
        el("input", { type: "checkbox", checked: ui[key], onChange: () => ((ui[key] = !ui[key]), render()) }),
        label,
      );
    const changed = Object.keys(config.terrain).length;
    const grid = el(
      "div",
      { class: "fe-terrains-grid fe-terrains-grid--tiles", style: "margin-top: 0;" },
      feWindow(tilesetName(tileset()), [
        row(
          feButton("Change Tileset", { variant: "primary", onClick: chooseTileset }),
          ...[1, 2, 3].map((z) =>
            feButton(`${z}x`, { variant: "icon", active: z === ui.zoom, onClick: () => ((ui.zoom = z), render()) }),
          ),
          toggle("Grid", "grid"),
          toggle("Terrain", "overlay"),
        ),
        row(
          el("span", { class: "fe-label" }, "Paint terrain"),
          swatch(ui.paint),
          select(terrainOptions(), String(ui.paint), (v) => {
            ui.paint = Number(v);
            slot = null;
            render();
          }),
          feButton(`Reset to Vanilla (${changed})`, {
            disabled: !changed,
            onClick: () =>
              showConfirmModal("Reset Terrain Assignments?", [el("p", {}, `Restore ${changed} metatile(s) to their vanilla terrain?`)], {
                onOkay: () => saveConfig(() => ({ terrain: {} })),
              }),
          }),
        ),
        config.shared.length ? note(`Terrain assignments are shared with tileset ${config.shared.join(", ")}.`) : null,
        ...sheetCanvas(),
      ]),
      feWindow("Auto-Tile Brushes", brushPanel()),
    );
    return el("div", { class: "showcase-col", style: "margin-top: 20px; gap: 20px;" }, graphicsPanel(current.graphics), grid, animPanel());
  };

  // ---------- Animated tiles (Tilesets tab) ----------

  /** A vanilla animation of the tileset ("v:<objAnimId>") or one of the project's (its id). */
  const animEntries = (): Array<{ key: string; label: string; doc: TileAnimDoc | null; objAnimId?: number }> => {
    if (!animList) return [];
    const active = tileset();
    const vanilla = animList.tilesets.find((t) => t.tileset === active.id)?.objAnimIds ?? [];
    const uses = ({ target, tileset: home }: TileAnimDoc) =>
      target
        ? target.tileset === active.id ||
          vanilla.some((v) => v.objAnimId === target.objAnimId) ||
          (target.chapter !== undefined && active.chapters.includes(target.chapter))
        : home === active.id;
    return [
      ...vanilla.map((v) => ({ key: `v:${v.objAnimId}`, label: `Vanilla ${v.objAnimId}`, doc: null, objAnimId: v.objAnimId })),
      ...animList.anims.filter(uses).map((doc) => ({ key: doc.id, label: `${doc.name} ★`, doc })),
    ];
  };

  const loadAnims = async () => {
    animList = await api.listTileAnims(slug);
    animFrames = null;
  };

  /** Run a tile animation change after the pending saves, then reload from the server. */
  const animTask = (work: () => Promise<unknown>) =>
    queue(async () => {
      try {
        await work();
      } finally {
        await loadAnims();
      }
    });

  const openSheet = async (doc: TileAnimDoc, editor: "aseprite" | "paintdotnet") => {
    const opened = await api.openAssetInAseprite(slug, doc.file, editor);
    const pal = opened.palette ? ` (palette "${opened.palette}" synced)` : "";
    showToast(`Opened ${doc.file} in ${opened.editor}${pal} — save it, then Reload Preview`, "success");
  };

  /** The animated tile strip, playing at 60 ticks per second until it leaves the page. */
  const animCanvas = ({ frames, tilesPerFrame }: TileAnimFrames) => {
    const height = (tilesPerFrame / 32) * 8;
    const canvas = el("canvas", {
      class: "fe-sprite",
      width: "256",
      height: String(height),
      style: `width: 512px; max-width: 100%; image-rendering: pixelated; background: #101830;`,
    });
    const context = canvas.getContext("2d")!;
    const images = frames.map((f) => Object.assign(new Image(), { src: f.image }));
    const total = frames.reduce((sum, f) => sum + f.duration, 0);
    const step = () => {
      if (!canvas.isConnected) return;
      let tick = Math.floor((performance.now() * 60) / 1000) % total;
      const at = frames.findIndex((f) => (tick -= f.duration) < 0);
      if (images[at].complete && images[at].naturalWidth) {
        context.clearRect(0, 0, 256, height);
        context.drawImage(images[at], 0, 0);
      }
      requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
    return canvas;
  };

  const newAnimModal = (selected: TileAnimDoc | null) => {
    const active = tileset();
    let n = 1;
    while (animList!.anims.some((a) => a.id === `anim_custom_${n}`)) n++;
    const id = el("input", { class: "fe-input" });
    id.value = `anim_custom_${n}`;
    const own = animList!.tilesets.find((t) => t.tileset === active.id)?.objAnimIds ?? [];
    const sources: Array<[string, string]> = [
      ...(selected ? [[`c:${selected.id}`, `Clone ${selected.name}`] as [string, string]] : []),
      ...animList!.vanilla
        .slice()
        .sort((a, b) => Number(own.some((o) => o.objAnimId === b.objAnimId)) - Number(own.some((o) => o.objAnimId === a.objAnimId)))
        .map((v): [string, string] => [`v:${v.objAnimId}`, `Vanilla animation ${v.objAnimId} (${v.frames.length} frames)`]),
      ["static", "This tileset's static tiles (2 frames)"],
    ];
    let source = !selected && !own.length ? "static" : sources[0][0];
    showConfirmModal(
      "New Custom Tile Animation",
      [field("Id", id), field("Start from", select(sources, source, (v) => (source = v)))],
      {
        onOkay: () =>
          animTask(async () => {
            const made = await api.newTileAnim(slug, {
              id: id.value.trim(),
              tileset: active.id,
              ...(source.startsWith("c:") ? { clone: source.slice(2) } : {}),
              ...(source.startsWith("v:") ? { source: Number(source.slice(2)) } : {}),
            });
            ui.anim = made.id;
          }),
      },
    );
  };

  const animPanel = (): HTMLElement => {
    const title = "Animated Tiles";
    if (!animList) {
      void loadAnims().then(() => root.isConnected && render(), fail);
      return feWindow(title, [note("Loading…")]);
    }
    const active = tileset();
    const entries = animEntries();
    const entry = entries.find((e) => e.key === ui.anim) ?? entries[0];
    const doc = entry?.doc ?? null;
    const own = animList.tilesets.find((t) => t.tileset === active.id)?.objAnimIds ?? [];
    const tabs = row(
      ...entries.map((e) =>
        tabButton(e.label, e.key === entry.key, () => {
          ui.anim = e.key;
          render();
        }),
      ),
    );
    const create = feButton("+ New Custom Tile Anim", { variant: "gold", onClick: () => newAnimModal(doc) });
    const reload = feButton("Reload Preview", {
      variant: "saphryn",
      onClick: () => animTask(async () => {}),
    });
    if (!entry) {
      return feWindow(title, [note("This tileset has no animated tiles. A new animation replaces tiles 0x100 and up of its graphics."), row(create, reload)]);
    }

    const bankKey = doc ? doc.paletteBank : ui.animBank[active.id];
    const key = `${active.id}:${entry.key}:${bankKey ?? "auto"}`;
    const frames = animFrames?.key === key ? animFrames.data : null;
    if (!frames && !doc?.error && animLoading !== key) {
      animLoading = key;
      void api
        .getTileAnimFrames(slug, { tileset: active.id, id: doc?.id, objAnimId: entry.objAnimId, bank: bankKey })
        .then((result) => {
          animFrames = { key, data: result };
          if (root.isConnected) render();
        }, fail)
        .finally(() => (animLoading = ""));
    }

    const durations =
      doc?.frames ?? animList.vanilla.find((v) => v.objAnimId === entry.objAnimId)?.frames ?? [];
    const putFrames = (next: Array<{ duration: number; from?: number }>) =>
      animTask(() => api.putTileAnim(slug, doc!.id, { frames: next }));
    const kept = () => doc!.frames.map((f, from) => ({ duration: f.duration, from }));
    const durationInputs = el(
      "div",
      { class: "showcase-row", style: "gap: 6px; flex-wrap: wrap;" },
      ...durations.map((f, i) => {
        const input = textInput(f.duration, (v) => {
          const next = kept();
          next[i].duration = Math.max(2, Math.min(600, Math.round(Number(v)) || 2));
          putFrames(next);
        }, "number");
        input.min = "2";
        input.max = "600";
        input.disabled = !doc;
        input.style.width = "70px";
        return el(
          "div",
          { class: "showcase-col", style: "gap: 2px; align-items: center;" },
          el("span", { class: "fe-label" }, `#${i}`),
          input,
          doc
            ? feButton("✕", {
                variant: "icon",
                title: `Remove frame ${i}`,
                disabled: durations.length === 1,
                onClick: () => putFrames(kept().filter((_, at) => at !== i)),
              })
            : null,
        );
      }),
    );

    const bank = doc ? doc.paletteBank : (frames?.paletteBank ?? 0);
    const bankSelect = select(
      Array.from({ length: 10 }, (_, i): [string, string] => [String(i), `Bank ${i}`]),
      String(bank),
      (v) => {
        if (doc) animTask(() => api.putTileAnim(slug, doc.id, { paletteBank: Number(v) }));
        else {
          ui.animBank[active.id] = Number(v);
          render();
        }
      },
    );

    const editAnimIn = (label: string, editor: "aseprite" | "paintdotnet") =>
      feButton(label, {
        variant: "primary",
        onClick: () =>
          animTask(async () => {
            let target = doc;
            if (!target) {
              target = await api.exportTileAnim(slug, entry.objAnimId!, active.id);
              ui.anim = target.id;
            }
            await openSheet(target, editor);
          }),
      });
    const edit = editAnimIn("Edit in Aseprite", "aseprite");
    const editPdn = editAnimIn("Edit in Paint.NET", "paintdotnet");

    let use: Child = null;
    if (doc) {
      const options: Array<[string, string]> = [
        ["", "Draft (not used in game)"],
        ...own.map((v): [string, string] => [`objAnimId:${v.objAnimId}`, `Replace vanilla animation ${v.objAnimId}`]),
        ...(active.custom ? [] : [[`tileset:${active.id}`, `All chapters of tileset ${active.id}`] as [string, string]]),
        ...active.chapters.map((c): [string, string] => [`chapter:${c}`, `ROM chapter slot ${c} only`]),
      ];
      const current = doc.target ? Object.entries(doc.target)[0].join(":") : "";
      if (!options.some(([v]) => v === current)) options.push([current, current]);
      use = field(
        "Used by",
        select(options, current, (v) => {
          const [kind, value] = v.split(":");
          animTask(() => api.putTileAnim(slug, doc.id, { target: v ? { [kind]: Number(value) } : null }));
        }),
      );
    }

    return feWindow(title, [
      tabs,
      doc?.error ? el("div", { class: "fe-warning" }, doc.error) : null,
      frames ? animCanvas(frames) : note(doc?.error ? "Fix sheet.png, then Reload Preview." : "Loading preview…"),
      row(el("span", { class: "fe-label" }, "Palette bank"), bankSelect),
      el("div", { class: "fe-label" }, "Frame durations (60fps ticks)"),
      durationInputs,
      doc
        ? row(feButton("+ Frame", { onClick: () => putFrames([...kept(), { duration: doc.frames[doc.frames.length - 1]?.duration ?? 30 }]) }))
        : note("Vanilla animation: Export it to edit pixels, frames and durations."),
      use,
      row(
        edit,
        editPdn,
        create,
        reload,
        feButton("Reset", {
          variant: "danger",
          disabled: !doc,
          onClick: () =>
            showConfirmModal("Delete Custom Tile Animation?", [el("p", {}, `Delete tile_anims/${doc!.id}? The game uses the vanilla tiles again.`)], {
              onOkay: () => animTask(() => api.deleteTileAnim(slug, doc!.id)),
            }),
        }),
      ),
    ]);
  };

  // ---------- Palettes tab ----------

  const loadPalette = (id: number) => {
    ui.tileset = id;
    currentPalette = null;
    void api
      .getTilesetPalette(slug, id)
      .then((pal) => {
        if (ui.tileset !== id || !root.isConnected) return;
        currentPalette = pal;
        render();
      })
      .catch(fail);
  };

  const savePalette = (colors: string[] | null) =>
    queue(async () => {
      if (!currentPalette) return;
      currentPalette = await api.putTilesetPalette(slug, currentPalette.tileset, colors);
      paletteRev = Date.now();
      dropImages(`/api/projects/${encodeURIComponent(slug)}/tilesets/`);
    });

  const applyShift = (hue: number, sat: number, bright: number, fromVanilla = false) => {
    if (!currentPalette) return;
    const base = fromVanilla ? currentPalette.vanilla : currentPalette.colors;
    const next = [...currentPalette.colors];
    const startBank = ui.scope === "bank" ? ui.bank : 0;
    const endBank = ui.scope === "bank" ? ui.bank + 1 : 10;
    for (let b = startBank; b < endBank; b++) {
      for (let i = 0; i < 16; i++) {
        const idx = b * 16 + i;
        next[idx] = shiftColor(base[idx], hue, sat, bright);
      }
    }
    savePalette(next);
  };

  const fillRamp = () => {
    if (!currentPalette) return;
    const a = Math.min(ui.rampStart, ui.rampEnd);
    const b = Math.max(ui.rampStart, ui.rampEnd);
    if (b - a < 2) {
      showToast("Pick two indices at least 2 apart to fill gaps between them");
      return;
    }
    const next = [...currentPalette.colors];
    const [r1, g1, b1] = hexToRgb(next[ui.bank * 16 + a]);
    const [r2, g2, b2] = hexToRgb(next[ui.bank * 16 + b]);
    for (let i = a + 1; i < b; i++) {
      const t = (i - a) / (b - a);
      next[ui.bank * 16 + i] = rgbToHex(r1 + (r2 - r1) * t, g1 + (g2 - g1) * t, b1 + (b2 - b1) * t);
    }
    savePalette(next);
  };

  const palettesTab = (): HTMLElement => {
    if (!currentPalette || currentPalette.tileset !== ui.tileset) {
      loadPalette(ui.tileset);
      return feWindow("Tileset Palette", [note("Loading palette…")]);
    }
    const pal = currentPalette;
    const activeIdx = ui.bank * 16 + ui.swatch;
    const colorPicker = el("input", { type: "color", class: "fe-pal-picker" });
    colorPicker.value = pal.colors[activeIdx];
    colorPicker.addEventListener("change", () => {
      const next = [...pal.colors];
      next[activeIdx] = colorPicker.value;
      savePalette(next);
    });

    const copySelect = select(
      tilesets.map((t) => [String(t.id), `Tileset ${t.id} (Pal ${t.palette})`]),
      String(pal.tileset),
      () => {},
    );
    const indexOptions: Array<[string, string]> = Array.from({ length: 16 }, (_, i) => [String(i), `#${i}`]);

    const banksGrid = el(
      "div",
      { class: "fe-pal-banks" },
      ...Array.from({ length: 10 }, (_, bank) =>
        el(
          "div",
          {
            class: `fe-pal-bank${bank === ui.bank ? " is-active" : ""}`,
            onClick: () => {
              if (ui.bank !== bank) {
                ui.bank = bank;
                render();
              }
            },
          },
          el("span", { class: "fe-pal-bank__label" }, `B${bank}`),
          ...Array.from({ length: 16 }, (_, i) => {
            const idx = bank * 16 + i;
            return el("button", {
              type: "button",
              class: `fe-pal-swatch${bank === ui.bank && i === ui.swatch ? " is-selected" : ""}`,
              style: `background: ${pal.colors[idx]};`,
              title: `Bank ${bank} #${i}: ${pal.colors[idx]}`,
              onClick: (e) => {
                e.stopPropagation();
                ui.bank = bank;
                ui.swatch = i;
                render();
              },
            });
          }),
        ),
      ),
    );

    const slider = (label: string, val: number, min: number, max: number, onSet: (n: number) => void) => {
      const inp = el("input", { type: "range", class: "fe-range", min: String(min), max: String(max) });
      inp.value = String(val);
      const out = el("span", { class: "fe-stat-val", style: "min-width: 40px;" }, String(val));
      inp.addEventListener("input", () => {
        const n = Number(inp.value);
        out.textContent = String(n);
        onSet(n);
      });
      return row(el("span", { class: "fe-label", style: "min-width: 56px;" }, label), inp, out);
    };

    const previewImg = el("img", {
      src: assetUrl.tileset(pal.tileset, slug, paletteRev),
      alt: `Tileset ${pal.tileset}`,
      class: "fe-pal-preview",
      width: "512",
      height: "512",
    });

    return el(
      "div",
      { class: "fe-terrains-grid fe-terrains-grid--pal" },
      feWindow(`Tileset ${pal.tileset} Palette (Asset ${pal.paletteAsset})`, [
        el(
          "div",
          { class: "showcase-col", style: "gap: 10px;" },
          row(
            feButton("Change Tileset", {
              variant: "primary",
              onClick: () => {
                let chosen = ui.tileset;
                showConfirmModal(
                  "Choose Tileset",
                  [feTilesetPicker({ slug, tilesets, selectedId: chosen, onSelect: (t) => (chosen = t.id) })],
                  { size: "large", onOkay: () => loadPalette(chosen) },
                );
              },
            }),
            pal.edited ? feBadge("EDITED", "gold") : feBadge("VANILLA", "flag"),
            feButton("Reset to Vanilla", {
              disabled: !pal.edited,
              onClick: () =>
                showConfirmModal("Reset Tileset Palette?", [el("p", {}, `Restore Tileset ${pal.tileset} to its vanilla FE8 colors?`)], {
                  onOkay: () => savePalette(null),
                }),
            }),
          ),
          pal.shared.length ? note(`Palette asset ${pal.paletteAsset} is shared with tileset ${pal.shared.join(", ")}.`) : null,
          row(
            el("span", { class: "fe-label" }, "Start from"),
            copySelect,
            feButton("Copy Palette", {
              variant: "gold",
              onClick: () =>
                void api
                  .getTilesetPalette(slug, Number(copySelect.value))
                  .then((src) => {
                    showToast(`Copied palette from Tileset ${src.tileset}`, "success");
                    savePalette(src.colors);
                  })
                  .catch(fail),
            }),
          ),
          banksGrid,
          row(
            el("span", { class: "fe-label" }, `Bank ${ui.bank} #${ui.swatch}`),
            colorPicker,
            el("code", { style: "font-size: 12px;" }, pal.colors[activeIdx]),
            feButton("Copy Bank", {
              onClick: () => {
                copiedBank = pal.colors.slice(ui.bank * 16, ui.bank * 16 + 16);
                showToast(`Copied Bank ${ui.bank}`);
              },
            }),
            feButton("Paste Bank", {
              disabled: !copiedBank,
              onClick: () => {
                if (!copiedBank) return;
                const next = [...pal.colors];
                next.splice(ui.bank * 16, 16, ...copiedBank);
                savePalette(next);
              },
            }),
          ),
          row(
            el("span", { class: "fe-label" }, "Fill Ramp"),
            select(indexOptions, String(ui.rampStart), (v) => (ui.rampStart = Number(v))),
            el("span", {}, "→"),
            select(indexOptions, String(ui.rampEnd), (v) => (ui.rampEnd = Number(v))),
            feButton("Fill Gaps", { variant: "saphryn", onClick: fillRamp }),
          ),
          el("div", { class: "fe-label", style: "margin-top: 4px;" }, "Quick Mood Presets (from Vanilla)"),
          row(
            ...([["all", "All 10 Banks"], ["bank", `Bank ${ui.bank} Only`]] as const).map(([s, lbl]) =>
              feButton(lbl, {
                variant: s === "all" ? "primary" : "gold",
                active: ui.scope === s,
                onClick: () => {
                  ui.scope = s;
                  render();
                },
              }),
            ),
          ),
          row(
            ...PALETTE_PRESETS.map((p) =>
              feButton(p.label, { onClick: () => applyShift(p.hue, p.sat, p.bright, true) }),
            ),
          ),
          slider("Hue", ui.hue, -180, 180, (n) => (ui.hue = n)),
          slider("Sat", ui.sat, -100, 100, (n) => (ui.sat = n)),
          slider("Bright", ui.bright, -60, 60, (n) => (ui.bright = n)),
          row(
            feButton("Apply Shift", {
              variant: "success",
              onClick: () => {
                applyShift(ui.hue, ui.sat, ui.bright, false);
                ui.hue = ui.sat = ui.bright = 0;
              },
            }),
            note("Colors automatically snap to GBA 15-bit BGR555."),
          ),
        ),
      ]),
      feWindow("Live Tileset Preview", [el("div", { class: "fe-pal-preview-wrap" }, previewImg)]),
    );
  };

  function render(): void {
    saveViewState(slug, "terrains", { ...ui });
    if (!allIds().includes(ui.terrain)) ui.terrain = 1;
    if (!allIds().includes(ui.paint)) ui.paint = 1;
    // A remembered tileset may be a clone that no longer exists.
    if (!tilesets.some((t) => t.id === ui.tileset)) ui.tileset = tilesets[0].id;
    const go = (tab: typeof ui.tab) => () => {
      ui.tab = tab;
      slot = null;
      current = null;
      currentPalette = null;
      animList = null;
      render();
    };
    const body = ui.tab === "terrains" ? terrainsTab() : ui.tab === "tilesets" ? tilesetsTab() : palettesTab();
    root.replaceChildren(
      el(
        "div",
        { class: "fe-tabs" },
        tabButton("Terrains", ui.tab === "terrains", go("terrains")),
        tabButton("Tilesets", ui.tab === "tilesets", go("tilesets")),
        tabButton("Palettes", ui.tab === "palettes", go("palettes")),
      ),
      body,
    );
  }

  render();
}
