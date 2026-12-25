/**
 * Terrains & Tilesets: terrain stats and movement costs, metatile -> terrain
 * painting and custom auto-tile brushes. Every change is saved immediately.
 */
import { api, assetUrl, TerrainOverride, TerrainsData, TerrainStats, TilesetConfig, TilesetInfo } from "../api";
import { Brush, EAST, neighbourMask, NORTH, SOUTH, WEST } from "../autotile";
import { drawMetatile, loadImage, terrainColour } from "../components/MapCanvas";
import { feTilesetPicker } from "../components/TilesetPicker";
import { Child, el, feBadge, feButton, feWindow, showConfirmModal, showToast } from "../ui/components";

type Tileset = TilesetInfo & { terrain: number[] };

interface TilesetData {
  id: number;
  config: TilesetConfig;
  brushes: Brush[];
}

/** UI state that survives switching tabs. */
const ui = {
  tab: "terrains" as "terrains" | "tilesets",
  terrain: 1,
  tileset: 1,
  paint: 1,
  zoom: 2,
  grid: true,
  overlay: true,
  brush: "",
};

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
  let current: TilesetData | null = null;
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
    const [config, brushes] = await Promise.all([api.getTilesetConfig(slug, id), api.getBrushes(slug, id)]);
    current = { id, config, brushes };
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
    const image = loadImage(assetUrl.tileset(active.id));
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
    const image = loadImage(assetUrl.tileset(tileset().id));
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

  const chooseTileset = () => {
    let chosen = tileset().id;
    const picker = feTilesetPicker({ tilesets, selectedId: chosen, onSelect: (t) => (chosen = t.id) });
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
    return el(
      "div",
      { class: "fe-terrains-grid fe-terrains-grid--tiles" },
      feWindow(`Tileset ${current.id}`, [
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
  };

  function render(): void {
    if (!allIds().includes(ui.terrain)) ui.terrain = 1;
    if (!allIds().includes(ui.paint)) ui.paint = 1;
    const go = (tab: typeof ui.tab) => () => {
      ui.tab = tab;
      slot = null;
      current = null;
      render();
    };
    const body = ui.tab === "terrains" ? terrainsTab() : tilesetsTab();
    root.replaceChildren(
      el("div", { class: "fe-tabs" }, tabButton("Terrains", ui.tab === "terrains", go("terrains")), tabButton("Tilesets", ui.tab === "tilesets", go("tilesets"))),
      body,
    );
  }

  render();
}
