/**
 * Map Editor: real FE8 tilesets and unit sprites, auto-tile terrain brushes,
 * units / waves, triggers, teleporters, push blocks, floors and map metadata.
 *
 * Grid, floors and tileset live in the map document. Units, waves, triggers,
 * flags and scripts live in the chapter that uses the map (that is what
 * tools/build_rom.py compiles); a map no chapter uses keeps them itself.
 */
import {
  api,
  assetUrl,
  Catalog,
  FolderNode,
  ItemsFile,
  ScriptList,
  TilesetIds,
  TilesetInfo,
  UnitsFile,
  WorkspaceState,
} from "../api";
import {
  Brush,
  brushOfTile,
  decodeGrid,
  EncodedGrid,
  encodeGrid,
  floodRegion,
  Grid,
  paintTerrain,
  resizeGrid,
} from "../autotile";
import { Cell, drawMetatile, loadImage, MapCanvas, Rect, terrainColour } from "../components/MapCanvas";
import { feTilesetPicker, feTilesetPreview } from "../components/TilesetPicker";
import { AssetTreeNode, Child, el, feAssetTree, feBadge, feButton, feIconSelect, feWindow, showConfirmModal, showToast } from "../ui/components";
import { IconName } from "../ui/icons";
import { loadViewState, saveViewState } from "../ui/persist";

// ---------- Document shapes ----------

type StatBonusKey = "hp" | "pow" | "skl" | "spd" | "def" | "res" | "lck" | "con";
const BONUS_KEYS: readonly StatBonusKey[] = ["hp", "pow", "skl", "spd", "def", "res", "lck", "con"];

interface Placement {
  unit: string;
  x: number;
  y: number;
  faction?: "player" | "enemy" | "npc";
  drop?: boolean;
  level?: number;
  bonuses?: Partial<Record<StatBonusKey, number>>;
  spawn?: [number, number];
  delay?: number;
}
interface Trigger {
  type: "area" | "switch";
  rect?: [number, number, number, number];
  x?: number;
  y?: number;
  flag: string;
  script: string;
  stopOnEntry?: boolean;
}
type ScriptStep = Record<string, unknown>;
interface Entities {
  units?: { player?: Placement[] };
  waves?: Record<string, Placement[]>;
  startingWaves?: string[];
  triggers?: Trigger[];
  flags?: Record<string, number>;
  scripts?: Record<string, ScriptStep[]>;
}
interface Spot {
  floor: number;
  x: number;
  y: number;
}
interface Marker {
  name: string;
  x: number;
  y: number;
}
interface Teleporter {
  a: Spot;
  b: Spot;
}
interface MapDoc extends EncodedGrid, Entities {
  id: string;
  name?: string;
  tileset: TilesetIds;
  floorName?: string;
  floors?: Array<EncodedGrid & { name: string }>;
  teleporters?: Teleporter[];
  pushBlocks?: Spot[];
  markers?: Marker[];
}
interface ChapterDoc extends Entities {
  id: string;
  map: string;
  rom_chapter?: number;
}

// ---------- Editor state ----------

interface Floor {
  name: string;
  grid: Grid;
  legend: Record<string, number>;
}
/** Everything undo/redo covers. */
interface Edit {
  name: string;
  tileset: TilesetIds;
  floors: Floor[];
  player: Placement[];
  waves: Record<string, Placement[]>;
  startingWaves: string[];
  triggers: Trigger[];
  flags: Record<string, number>;
  scripts: Record<string, ScriptStep[]>;
  teleporters: Teleporter[];
  blocks: Spot[];
  markers: Marker[];
}
interface MapSession {
  id: string;
  doc: MapDoc;
  chapter: ChapterDoc | null;
  edit: Edit;
  saved: string;
  undo: string[];
  redo: string[];
}
type Tileset = TilesetInfo & { terrain: number[] };
interface ProjectData {
  slug: string;
  catalog: Catalog;
  tilesets: Tileset[];
  terrainNames: string[];
  brushes: Map<number, Brush[]>;
  units: UnitsFile;
  items: ItemsFile;
  folders: FolderNode[];
  chapters: ChapterDoc[];
  scriptFunctions: NonNullable<ScriptList["functions"]>;
  map: MapSession | null;
  buildError: string | null;
}

type Tool = "select" | "brush" | "rect" | "fill" | "pick" | "unit" | "trigger" | "marker" | "portal" | "block";
const TOOLS: Array<{ id: Tool; icon: IconName; title: string; shortcut?: string }> = [
  { id: "select", icon: "select", title: "Select / move units (M)", shortcut: "m" },
  { id: "brush", icon: "brush", title: "Brush (B)", shortcut: "b" },
  { id: "rect", icon: "rect", title: "Rect" },
  { id: "fill", icon: "fill", title: "Fill (F)", shortcut: "f" },
  { id: "pick", icon: "pick", title: "Eyedropper (K)", shortcut: "k" },
  { id: "unit", icon: "unit", title: "Unit (right-click removes) (U)", shortcut: "u" },
  { id: "trigger", icon: "trigger", title: "Trigger (drag an AREA; right-click removes)" },
  { id: "marker", icon: "rename", title: "Marker (click tile to place/rename; right-click removes) (N)", shortcut: "n" },
  { id: "portal", icon: "portal", title: "Teleporter (click two pads) (P)", shortcut: "p" },
  { id: "block", icon: "block", title: "Push Block" },
];

const projectsCache = new Map<string, ProjectData>();
let activeSave: (() => Promise<void> | null) | null = null;
let keyHandler: ((e: KeyboardEvent) => void) | null = null;
let keyUpHandler: ((e: KeyboardEvent) => void) | null = null;
let blurHandler: (() => void) | null = null;

const snapshot = (edit: Edit) => JSON.stringify(edit);
const isDirty = (map: MapSession | null) => !!map && snapshot(map.edit) !== map.saved;
const message = (error: unknown) => (error instanceof Error ? error.message : String(error));
const fail = (error: unknown) => showToast(message(error), "danger");

window.addEventListener("beforeunload", (e) => {
  if ([...projectsCache.values()].some((p) => isDirty(p.map))) e.preventDefault();
});
window.addEventListener("keydown", (e) => keyHandler?.(e));
window.addEventListener("keyup", (e) => keyUpHandler?.(e));
window.addEventListener("blur", () => blurHandler?.());

/** Forget cached data for a deleted project (its slug may be reused). */
export function dropMapSession(slug: string): void {
  projectsCache.delete(slug);
}

export function mapIsDirty(slug: string): boolean {
  return isDirty(projectsCache.get(slug)?.map ?? null);
}

/** Close the cached map (if it is a different one) so the editor opens `id` next. */
export function closeOtherMap(slug: string, id: string): void {
  const data = projectsCache.get(slug);
  if (data?.map && data.map.id !== id) data.map = null;
}

/** Another view reorganized the map folders. */
export function setMapFolders(slug: string, folders: FolderNode[]): void {
  const data = projectsCache.get(slug);
  if (data) data.folders = folders;
}

/** Save from outside the view (app bar). Null when the Map Editor is not showing. */
export function saveActiveMap(): Promise<void> | null {
  return activeSave ? activeSave() : null;
}

/** Save this project's unsaved map edits, whichever view is showing. */
export async function savePendingMap(slug: string): Promise<void> {
  const data = projectsCache.get(slug);
  if (data && isDirty(data.map)) await saveMap(data);
}

// ---------- Loading ----------

async function loadProject(slug: string): Promise<ProjectData> {
  const cached = projectsCache.get(slug);
  if (cached) {
    await refreshTerrain(cached);
    return cached;
  }
  const [catalog, tilesets, terrainNames, units, items, folders, scripts] = await Promise.all([
    api.getCatalog(slug),
    api.getProjectTilesets(slug),
    api.getTerrainNames(slug),
    api.getUnits(slug),
    api.getItems(slug),
    api.getFolders(slug),
    api.listScripts(slug),
  ]);
  const chapters = await Promise.all(catalog.chapters.map((c) => api.getDocument<ChapterDoc>(slug, "chapters", c.id)));
  const data: ProjectData = {
    slug,
    catalog,
    tilesets,
    terrainNames,
    brushes: new Map(),
    units,
    items,
    folders: folders.maps,
    chapters,
    scriptFunctions: scripts.functions ?? [],
    map: null,
    buildError: null,
  };
  projectsCache.set(slug, data);
  return data;
}

/** Pick up catalog (class footprints), terrain and brush edits made in other apps, keeping unsaved map edits. */
async function refreshTerrain(data: ProjectData): Promise<void> {
  const [catalog, tilesets, terrainNames, scripts] = await Promise.all([
    api.getCatalog(data.slug),
    api.getProjectTilesets(data.slug),
    api.getTerrainNames(data.slug),
    api.listScripts(data.slug),
  ]);
  data.catalog = catalog;
  data.tilesets = tilesets;
  data.terrainNames = terrainNames;
  data.scriptFunctions = scripts.functions ?? [];
  data.brushes.clear();
  if (data.map) await loadBrushes(data, data.map.edit.tileset);
}

const sameTileset = (a: TilesetIds, b: TilesetIds) =>
  a.obj1 === b.obj1 && a.obj2 === b.obj2 && a.palette === b.palette && a.config === b.config;

function tilesetOf(data: ProjectData, ids: TilesetIds): Tileset {
  const found = data.tilesets.find((t) => sameTileset(t, ids));
  if (!found) throw new Error("This map uses a tileset the base ROM does not have");
  return found;
}

async function loadBrushes(data: ProjectData, ids: TilesetIds): Promise<Brush[]> {
  const { id } = tilesetOf(data, ids);
  let brushes = data.brushes.get(id);
  if (!brushes) {
    brushes = await api.getBrushes(data.slug, id);
    data.brushes.set(id, brushes);
  }
  return brushes;
}

async function openMap(data: ProjectData, id: string): Promise<MapSession> {
  const doc = await api.getDocument<MapDoc>(data.slug, "maps", id);
  await loadBrushes(data, doc.tileset);
  const chapter = data.chapters.find((c) => c.map === id) ?? null;
  const host: Entities = chapter ?? doc;
  const floor = (name: string, encoded: EncodedGrid): Floor => ({
    name,
    grid: decodeGrid(encoded),
    legend: encoded.legend,
  });
  const edit: Edit = structuredClone({
    name: doc.name ?? id,
    tileset: doc.tileset,
    floors: [floor(doc.floorName ?? "Floor 0", doc), ...(doc.floors ?? []).map((f) => floor(f.name, f))],
    player: host.units?.player ?? [],
    waves: host.waves ?? {},
    startingWaves:
      host.startingWaves ??
      Object.keys(host.waves ?? {}).filter((k) => /^initial/i.test(k)),
    triggers: host.triggers ?? [],
    flags: host.flags ?? {},
    scripts: host.scripts ?? {},
    teleporters: doc.teleporters ?? [],
    blocks: doc.pushBlocks ?? [],
    markers: doc.markers ?? [],
  });
  data.map = { id, doc, chapter, edit, saved: snapshot(edit), undo: [], redo: [] };
  data.buildError = null;
  return data.map;
}

async function saveMap(data: ProjectData): Promise<void> {
  const map = data.map;
  if (!map) return;
  const edit = map.edit;
  const saved = snapshot(edit);
  const [ground, ...upper] = edit.floors;
  const doc: MapDoc = {
    ...map.doc,
    name: edit.name,
    tileset: edit.tileset,
    ...encodeGrid(ground.grid, ground.legend),
    floorName: ground.name,
    floors: upper.map((f) => ({ name: f.name, ...encodeGrid(f.grid, f.legend) })),
    teleporters: edit.teleporters,
    pushBlocks: edit.blocks,
    markers: edit.markers,
  };
  const entities: Entities = {
    units: { ...(map.chapter ?? map.doc).units, player: edit.player },
    waves: edit.waves,
    startingWaves: edit.startingWaves,
    triggers: edit.triggers,
    flags: edit.flags,
    scripts: edit.scripts,
  };
  let chapter: ChapterDoc | null = null;
  if (map.chapter) {
    chapter = { ...map.chapter, ...structuredClone(entities) };
    for (const key of ["units", "waves", "startingWaves", "triggers", "flags", "scripts"] as const) delete doc[key];
  } else {
    Object.assign(doc, structuredClone(entities));
  }

  await api.putDocument(data.slug, "maps", map.id, doc);
  if (chapter) {
    await api.putDocument(data.slug, "chapters", chapter.id, chapter);
    data.chapters = data.chapters.map((c) => (c.id === chapter.id ? chapter : c));
    map.chapter = chapter;
  }
  map.doc = doc;
  map.saved = saved;
  data.buildError = null;
  showToast(`Saved ${map.id}.json`, "success");
}

// ---------- Small DOM helpers ----------

const dim = "font-size: 12px; color: var(--fe-text-dim);";
const note = (text: string) => el("div", { style: dim }, text);
const row = (...children: Child[]) => el("div", { class: "showcase-row", style: "gap: 6px;" }, ...children);
const field = (label: string, control: Node) =>
  el("div", { class: "fe-field" }, el("label", { class: "fe-label" }, label), control);
const tab = (label: string, active: boolean, onClick: () => void) =>
  el("button", { type: "button", class: active ? "fe-tab is-active" : "fe-tab", onClick }, label);

function select(options: Array<[string, string]>, value: string, onChange: (value: string) => void): HTMLSelectElement {
  const node = el(
    "select",
    { class: "fe-select", onChange: () => onChange(node.value) },
    ...options.map(([v, label]) => el("option", { value: v }, label)),
  );
  node.value = value;
  return node;
}

function input(value: string | number, onChange?: (value: string) => void, type = "text"): HTMLInputElement {
  const node = el("input", { class: "fe-input", type, onChange: () => onChange?.(node.value) });
  node.value = String(value);
  return node;
}

function metatile(sheet: HTMLImageElement, tile: number, size = 32): HTMLCanvasElement {
  const canvas = el("canvas", { class: "fe-sprite", width: String(size), height: String(size) });
  const draw = () => drawMetatile(canvas.getContext("2d")!, sheet, tile, 0, 0, size);
  if (sheet.complete) draw();
  else sheet.addEventListener("load", draw, { once: true });
  return canvas;
}

// ---------- View ----------

export interface MapViewContext {
  slug: string | null;
  /** Resolves once the project's saved workspace has loaded. */
  ready: Promise<unknown>;
  workspace: () => WorkspaceState | null;
  saveState: () => void;
  editClass?: (classId: number) => void;
  editScript?: (scriptFile: string) => void;
}

export function renderMapEditor(ctx: MapViewContext): HTMLElement {
  activeSave = null;
  keyHandler = null;
  const root = el("div", { class: "fe-mapeditor-host" }, feWindow("Map Editor", [note("Loading…")]));
  const show = (text: string) => root.replaceChildren(feWindow("Map Editor", [note(text)]));
  const slug = ctx.slug;
  if (!slug) {
    show("Open a project in Project Select first.");
    return root;
  }
  void (async () => {
    await ctx.ready;
    const data = await loadProject(slug);
    const workspace = ctx.workspace();
    const ids = data.catalog.maps.map((m) => m.id);
    const last = workspace?.map && ids.includes(workspace.map) ? workspace.map : ids[0];
    if (!data.map && last) await openMap(data, last);
    mountEditor(root, data, ctx);
  })().catch((error) => show(`Could not load the map editor: ${message(error)}`));
  return root;
}

function mountEditor(root: HTMLElement, data: ProjectData, ctx: MapViewContext): void {
  const workspace = ctx.workspace();
  let tool: Tool = TOOLS.some((t) => t.id === workspace?.tool) ? (workspace!.tool as Tool) : "brush";
  let zoom = Math.min(4, Math.max(1, Math.round(workspace?.zoom || 2)));
  let floorIndex = workspace?.floor ?? 0;
  const savedView = loadViewState(data.slug, "map", {
    paletteMode: "terrain" as "terrain" | "raw",
    rawTile: -1,
    sheetScroll: 0,
    sheetScrollX: 0,
    sheetZoom: 1,
    sheetGrid: false,
    sheetTerrain: false,
    animate: true,
  });
  let paletteMode: "terrain" | "raw" = savedView.paletteMode === "raw" ? "raw" : "terrain";
  let brushId = "road";
  let rawTile = savedView.rawTile; // defaults to the tileset's plains tile
  let inspector: "Selection" | "Units" | "Waves" | "Triggers" | "Meta" = "Selection";
  let showGrid = true;
  let showTriggers = true;
  let showMarkers = true;
  let showTerrain = false;
  let showUnitNames = false;
  let selected: Cell | null = null;
  let selectedTrigger = -1;
  let hover: Cell | null = null;
  let group = "player";
  let template = Object.keys(data.units.units)[0] ?? "";
  let triggerType: "area" | "switch" = "area";
  let triggerFlag = "";
  let triggerScript = "";
  let pendingPad: Spot | null = null;
  let anchor: Cell | null = null;
  let preview: Rect | null = null;
  let dragged: Placement | null = null;
  let grab: Cell = { x: 0, y: 0 }; // tile of the dragged unit under the pointer, from its anchor
  let stroke: string | null = null;
  let sheetScroll = savedView.sheetScroll;
  let sheetScrollX = savedView.sheetScrollX;
  let sheetZoom = savedView.sheetZoom;
  let sheetGrid = savedView.sheetGrid;
  let sheetTerrain = savedView.sheetTerrain;
  let sheetScrollTimer = 0;
  let animate = savedView.animate !== false;
  const savePaletteView = () =>
    saveViewState(data.slug, "map", { paletteMode, rawTile, sheetScroll, sheetScrollX, sheetZoom, sheetGrid, sheetTerrain, animate });
  let stamp: { width: number; height: number; tiles: number[] } | null = null;
  let pickingRect = false;
  const hiddenWaves = new Set<string>();
  const hiddenTriggers = new Set<number>();
  const expandedUnits = new Set<string>();
  const waveFactions = new Map<string, "player" | "enemy" | "npc">();

  const session = () => data.map!;
  const edit = () => session().edit;
  const floor = () => edit().floors[floorIndex];
  const tileset = () => tilesetOf(data, edit().tileset);
  const brushes = () => data.brushes.get(tileset().id) ?? [];
  const terrainOf = (tile: number) => tileset().terrain[tile >> 2] ?? 0;
  const terrainName = (tile: number) => data.terrainNames[terrainOf(tile)] ?? `Terrain ${terrainOf(tile)}`;
  const sheet = () => loadImage(assetUrl.tileset(tileset().id, data.slug));

  // ----- Units -----
  const groups = () => ["player", ...Object.keys(edit().waves)];
  const groupList = (name: string) => (name === "player" ? edit().player : edit().waves[name]);
  const footprintOf = (p: Placement): [number, number] => {
    const unit = data.units.units[p.unit];
    return unit?.footprint ?? data.catalog.classes.find((c) => c.id === unit?.class)?.footprint ?? [1, 1];
  };
  const unitCovers = (p: Placement, cell: Cell) => {
    const [width, height] = footprintOf(p);
    return cell.x >= p.x && cell.y >= p.y && cell.x < p.x + width && cell.y < p.y + height;
  };
  /** `value` as an anchor coordinate that keeps `size` tiles inside a map edge of `length`. */
  const clampAnchor = (value: number, size: number, length: number) => Math.max(0, Math.min(value, length - size));
  /** Units covering a tile, the ones anchored on it first. */
  const unitsAt = (cell: Cell) =>
    floorIndex !== 0
      ? []
      : groups()
          .filter((g) => !hiddenWaves.has(g))
          .flatMap((g) => groupList(g).filter((p) => unitCovers(p, cell)).map((p) => ({ group: g, p })))
          .sort((a, b) => Number(b.p.x === cell.x && b.p.y === cell.y) - Number(a.p.x === cell.x && a.p.y === cell.y));
  /** Drag a unit so the grabbed tile follows the pointer, if its whole footprint fits there. */
  const moveDragged = (p: Placement, cell: Cell) => {
    const x = cell.x - grab.x;
    const y = cell.y - grab.y;
    const [width, height] = footprintOf(p);
    const { grid } = floor();
    if (x < 0 || y < 0 || x + width > grid.width || y + height > grid.height) return;
    for (let dy = 0; dy < height; dy++)
      for (let dx = 0; dx < width; dx++)
        if (unitsAt({ x: x + dx, y: y + dy }).some((other) => other.p !== p)) return;
    p.x = x;
    p.y = y;
    selected = cell;
  };
  const factionOf = (g: string, p: Placement): "player" | "enemy" | "npc" =>
    p.faction ?? data.units.units[p.unit]?.faction ?? (g === "player" ? "player" : "enemy");
  const waveFactionOf = (g: string): "player" | "enemy" | "npc" => {
    if (g === "player") return "player";
    const explicit = waveFactions.get(g);
    if (explicit) return explicit;
    const list = groupList(g);
    if (list.length) {
      const first = factionOf(g, list[0]);
      if (list.every((p) => factionOf(g, p) === first)) return first;
    }
    return "enemy";
  };
  const isEnemyUnit = (g: string, p: Placement) => factionOf(g, p) !== "player";
  const isReinforcementGroup = (g: string) => g !== "player" && !edit().startingWaves.includes(g);
  const spriteUrl = (key: string, faction: "player" | "enemy" | "npc"): string | null => {
    const unit = data.units.units[key];
    const unitClass = data.catalog.classes.find((c) => c.id === unit?.class);
    return unitClass ? assetUrl.mapSprite(unitClass.spriteId, faction, data.slug) : null;
  };
  const sprite = (key: string, faction: "player" | "enemy" | "npc") => {
    const url = spriteUrl(key, faction);
    return el("span", { class: "fe-sprite-box" }, url ? el("img", { class: "fe-sprite", src: url, alt: key, title: key }) : null);
  };
  const removeUnit = (name: string, placement: Placement) => {
    const list = groupList(name);
    list.splice(list.indexOf(placement), 1);
  };

  // ----- Triggers -----
  const covers = (t: Trigger, cell: Cell) =>
    t.type === "area"
      ? cell.x >= t.rect![0] && cell.y >= t.rect![1] && cell.x <= t.rect![2] && cell.y <= t.rect![3]
      : t.x === cell.x && t.y === cell.y;
  const spotAt = (spot: Spot, cell: Cell) => spot.floor === floorIndex && spot.x === cell.x && spot.y === cell.y;

  // ----- History -----
  const commit = (before: string) => {
    if (snapshot(edit()) === before) return;
    session().undo.push(before);
    if (session().undo.length > 100) session().undo.shift();
    session().redo = [];
  };
  const mutate = (change: () => void) => {
    const before = snapshot(edit());
    change();
    commit(before);
    renderAll();
  };
  const travel = async (from: "undo" | "redo") => {
    const map = data.map;
    const next = map?.[from].pop();
    if (!map || !next) return;
    map[from === "undo" ? "redo" : "undo"].push(snapshot(map.edit));
    map.edit = JSON.parse(next) as Edit;
    await loadBrushes(data, map.edit.tileset);
    selected = null;
    selectedTrigger = -1;
    pendingPad = null;
    renderAll();
  };

  // ----- Painting -----
  const stampAt = (origin: Cell) => {
    if (!stamp) return;
    const grid = floor().grid;
    for (let dy = 0; dy < stamp.height; dy++) {
      const y = origin.y + dy;
      if (y < 0 || y >= grid.height) continue;
      for (let dx = 0; dx < stamp.width; dx++) {
        const x = origin.x + dx;
        if (x < 0 || x >= grid.width) continue;
        grid.tiles[y * grid.width + x] = stamp.tiles[dy * stamp.width + dx];
      }
    }
  };

  const paint = (cells: Array<[number, number]>) => {
    const grid = floor().grid;
    if (paletteMode === "raw" && stamp && tool === "brush") {
      for (const [x, y] of cells) stampAt({ x, y });
      return;
    }
    const brush = brushes().find((b) => b.id === brushId) ?? brushes()[0];
    if (paletteMode === "terrain" && brush) paintTerrain(grid, cells, brush, brushes(), terrainOf);
    else if (rawTile >= 0) for (const [x, y] of cells) grid.tiles[y * grid.width + x] = rawTile;
  };

  const pick = (cell: Cell) => {
    stamp = null;
    const tile = floor().grid.tiles[cell.y * floor().grid.width + cell.x];
    const brush = brushOfTile(tile, brushes(), terrainOf);
    if (paletteMode === "terrain" && brush) brushId = brush.id;
    else {
      paletteMode = "raw";
      rawTile = tile;
    }
    tool = "brush";
    persist();
  };

  const captureStamp = (rect: Rect) => {
    const w = rect.x2 - rect.x1 + 1;
    const h = rect.y2 - rect.y1 + 1;
    if (w === 1 && h === 1) {
      pick({ x: rect.x1, y: rect.y1 });
      return;
    }
    const grid = floor().grid;
    const tiles: number[] = [];
    for (let y = rect.y1; y <= rect.y2; y++) {
      for (let x = rect.x1; x <= rect.x2; x++) {
        tiles.push(grid.tiles[y * grid.width + x]);
      }
    }
    stamp = { width: w, height: h, tiles };
    paletteMode = "raw";
    rawTile = tiles[0];
    tool = "brush";
    persist();
    showToast(`Captured ${w}×${h} tile stamp`);
  };

  const placeUnit = (cell: Cell) => {
    if (!data.units.units[template]) {
      showToast("Create a unit template first (Units → + New Unit)", "danger");
      return;
    }
    if (!groupList(group)) group = "player";
    const placement: Placement = { unit: template, x: cell.x, y: cell.y };
    const [width, height] = footprintOf(placement);
    placement.x = clampAnchor(cell.x, width, floor().grid.width);
    placement.y = clampAnchor(cell.y, height, floor().grid.height);
    const wf = waveFactionOf(group);
    if (group !== "player" && wf !== "enemy") placement.faction = wf;
    groupList(group).push(placement);
  };

  const addTrigger = (area: Rect) => {
    const flag = triggerFlag.trim() || Object.keys(edit().flags)[0] || "trigger";
    const script = triggerScript.trim() || Object.keys(edit().waves)[0] || "event";
    if (!(flag in edit().flags)) {
      const used = new Set(Object.values(edit().flags));
      let id = 8;
      while (used.has(id)) id++;
      if (id > 39) {
        showToast("All event flags 8..39 are in use", "danger");
        return;
      }
      edit().flags[flag] = id;
    }
    edit().scripts[script] ??= edit().waves[script] ? [{ load: script }] : [];
    if (triggerType === "area") {
      edit().triggers.push({ type: "area", rect: [area.x1, area.y1, area.x2, area.y2], flag, script });
    } else {
      const { grid } = floor();
      const kind = terrainOf(grid.tiles[area.y1 * grid.width + area.x1]);
      if (kind !== 3 && kind !== 5) showToast("LOCA switches only build on a house or village tile", "danger");
      edit().triggers.push({ type: "switch", x: area.x1, y: area.y1, flag, script });
    }
    selectedTrigger = edit().triggers.length - 1;
  };

  // ----- Canvas events -----
  const canvas = new MapCanvas({
    down: (cell, button) => {
      stroke = snapshot(edit());
      const upperFloor = floorIndex !== 0 && (tool === "unit" || tool === "trigger");
      if (upperFloor) {
        showToast("Units and triggers live on the first floor until multi-floor support (HACK-02)", "danger");
        return;
      }
      if (button === 2 && !["unit", "trigger", "portal", "block"].includes(tool)) {
        // Tiled-style right-click: eyedropper on click, multi-tile stamp brush on drag
        pickingRect = true;
        anchor = cell;
        preview = { x1: cell.x, y1: cell.y, x2: cell.x, y2: cell.y };
        stroke = null;
        draw();
        return;
      }
      if (tool === "select") {
        selected = cell;
        inspector = "Selection";
        dragged = unitsAt(cell)[0]?.p ?? null;
        grab = dragged ? { x: cell.x - dragged.x, y: cell.y - dragged.y } : { x: 0, y: 0 };
        selectedTrigger = floorIndex === 0 ? edit().triggers.findIndex((t) => covers(t, cell)) : -1;
      } else if (tool === "brush") {
        paint([[cell.x, cell.y]]);
      } else if (tool === "rect") {
        anchor = cell;
        preview = { x1: cell.x, y1: cell.y, x2: cell.x, y2: cell.y };
      } else if (tool === "fill") {
        // Terrain mode fills one kind of terrain; raw mode fills one exact tile.
        const key = paletteMode === "terrain" ? terrainOf : (tile: number) => tile;
        paint(floodRegion(floor().grid, cell.x, cell.y, key));
      } else if (tool === "pick") {
        pick(cell);
      } else if (tool === "unit") {
        const here = unitsAt(cell)[0];
        if (button === 2) {
          if (here) removeUnit(here.group, here.p);
        } else {
          if (!here) placeUnit(cell);
          selected = cell;
          dragged = here?.p ?? null;
          grab = here ? { x: cell.x - here.p.x, y: cell.y - here.p.y } : { x: 0, y: 0 };
        }
      } else if (tool === "trigger") {
        if (button === 2) {
          edit().triggers = edit().triggers.filter((t) => !covers(t, cell));
          selectedTrigger = -1;
        } else {
          anchor = cell;
          preview = { x1: cell.x, y1: cell.y, x2: cell.x, y2: cell.y };
        }
      } else if (tool === "marker") {
        if (button === 2) {
          edit().markers = edit().markers.filter((m) => !(m.x === cell.x && m.y === cell.y));
        } else {
          const existing = edit().markers.find((m) => m.x === cell.x && m.y === cell.y);
          let n = 1;
          while (edit().markers.some((m) => m.name === `marker${n}`)) n++;
          const nameInput = input(existing ? existing.name : `marker${n}`);
          showConfirmModal(
            existing ? `Rename Marker (${cell.x}, ${cell.y})` : `Place Marker at (${cell.x}, ${cell.y})`,
            [
              el("p", { style: "margin: 0 0 8px;" }, "Use this name in RPGScript instead of (x, y) — e.g. +moveUnit(orion, alley) or +camera(cart)."),
              field("Marker name (a-z, 0-9, _)", nameInput),
            ],
            {
              onOkay: () => {
                const clean = nameInput.value.trim().toLowerCase().replace(/[^a-z0-9_-]+/g, "_");
                if (!clean || !/^[a-z0-9][a-z0-9_-]{0,47}$/.test(clean)) {
                  showToast("Marker name must start with a letter or number", "danger");
                  return;
                }
                if (edit().markers.some((m) => m !== existing && m.name === clean)) {
                  showToast(`Marker "${clean}" already exists on this map`, "danger");
                  return;
                }
                mutate(() => {
                  if (existing) existing.name = clean;
                  else edit().markers.push({ name: clean, x: cell.x, y: cell.y });
                  selected = cell;
                });
              },
            },
          );
          nameInput.select();
          stroke = null;
        }
      } else if (tool === "portal") {
        const existing = edit().teleporters.findIndex((t) => spotAt(t.a, cell) || spotAt(t.b, cell));
        const spot = { floor: floorIndex, x: cell.x, y: cell.y };
        if (existing >= 0) edit().teleporters.splice(existing, 1);
        else if (button === 2 || (pendingPad && spotAt(pendingPad, cell))) pendingPad = null;
        else if (pendingPad) {
          edit().teleporters.push({ a: pendingPad, b: spot });
          pendingPad = null;
        } else {
          pendingPad = spot;
          showToast("Now click the destination pad (any floor)");
        }
      } else if (tool === "block") {
        const existing = edit().blocks.findIndex((b) => spotAt(b, cell));
        if (existing >= 0) edit().blocks.splice(existing, 1);
        else if (button !== 2) edit().blocks.push({ floor: floorIndex, ...cell });
      }
      draw();
    },
    drag: (cell) => {
      if (anchor) {
        preview = {
          x1: Math.min(anchor.x, cell.x),
          y1: Math.min(anchor.y, cell.y),
          x2: Math.max(anchor.x, cell.x),
          y2: Math.max(anchor.y, cell.y),
        };
      } else if (tool === "brush" && stroke !== null) {
        paint([[cell.x, cell.y]]);
      } else if (dragged) {
        moveDragged(dragged, cell);
      }
    },
    hover: (cell) => {
      hover = cell;
      draw();
    },
    up: () => {
      if (pickingRect && preview) {
        captureStamp(preview);
        pickingRect = false;
        anchor = preview = null;
        renderAll();
        return;
      }
      if (preview && anchor) {
        if (tool === "trigger") addTrigger(preview);
        else {
          const cells: Array<[number, number]> = [];
          for (let y = preview.y1; y <= preview.y2; y++) {
            for (let x = preview.x1; x <= preview.x2; x++) cells.push([x, y]);
          }
          paint(cells);
        }
      }
      pickingRect = false;
      anchor = preview = null;
      dragged = null;
      if (stroke !== null) commit(stroke);
      stroke = null;
      renderAll();
    },
  });

  // ----- Layout -----
  const mapBar = el("div", { class: "fe-mapbar" });
  const floorTabs = el("div", { class: "fe-tabs" });
  const toolbar = el("div", { class: "showcase-row", style: "gap: 4px; margin: 8px 0;" });
  const viewport = el("div", { class: "fe-mapscroll" }, canvas.element);
  const status = el("div", { class: "mockup-statusbar" });
  const palette = el("div", { class: "showcase-col", style: "gap: 6px;" });
  const inspectorTabs = el("div", { class: "fe-tabs" });
  const inspectorBody = el("div", { class: "showcase-col", style: "margin-top: 10px; gap: 8px;" });

  let scrollTimer = 0;
  const persist = () => {
    const state = ctx.workspace();
    if (!state) return;
    Object.assign(state, {
      map: data.map?.id ?? null,
      floor: floorIndex,
      zoom,
      tool,
      pan: { x: viewport.scrollLeft, y: viewport.scrollTop },
    });
    ctx.saveState();
    savePaletteView();
  };
  viewport.addEventListener("scroll", () => {
    window.clearTimeout(scrollTimer);
    scrollTimer = window.setTimeout(() => root.isConnected && persist(), 500);
  });

  // ----- Animated tiles -----
  let animation: { key: string; metatiles: Set<number>; images: HTMLImageElement[]; durations: number[] } | null = null;
  let animationTimer = 0;
  /** Index of the frame on screen at this moment (60 ticks per second). */
  const animationClock = (durations: number[]) => {
    const total = durations.reduce((sum, d) => sum + d, 0);
    let tick = Math.floor((performance.now() * 60) / 1000) % total;
    const index = durations.findIndex((d) => (tick -= d) < 0);
    return { index, left: (-tick * 1000) / 60 };
  };
  const tick = () => {
    window.clearTimeout(animationTimer);
    if (!root.isConnected || !animate || !animation?.images.length) return;
    draw();
  };
  const currentAnimation = () => {
    if (!animate) return null;
    const id = tileset().id;
    const slot = data.map?.chapter?.rom_chapter;
    const key = `${id}:${slot ?? ""}`;
    if (animation?.key !== key) {
      const loading = (animation = { key, metatiles: new Set<number>(), images: [], durations: [] });
      api.getTileAnimPreview(data.slug, id, slot).then((result) => {
        if (animation !== loading) return;
        if (result.error) showToast(`Tile animation: ${result.error}`, "danger");
        const images = result.frames.map((f) => Object.assign(new Image(), { src: f.image }));
        void Promise.all(images.map((image) => image.decode())).then(() => {
          if (animation !== loading) return;
          Object.assign(loading, {
            metatiles: new Set(result.metatiles),
            images,
            durations: result.frames.map((f) => f.duration),
          });
          tick();
        });
      }, fail);
    }
    if (!animation.images.length) return null;
    const { index, left } = animationClock(animation.durations);
    window.clearTimeout(animationTimer);
    animationTimer = window.setTimeout(tick, left + 1);
    return { sheet: animation.images[index], metatiles: animation.metatiles };
  };

  const draw = () => {
    if (!data.map) return;
    const { grid } = floor();
    const onGround = floorIndex === 0;
    canvas.draw({
      grid,
      sheet: sheet(),
      terrain: tileset().terrain,
      zoom,
      showGrid,
      showTriggers,
      showMarkers,
      showTerrain,
      showUnitNames,
      animation: currentAnimation(),
      units: onGround
        ? groups()
            .filter((g) => !hiddenWaves.has(g))
            .flatMap((g) =>
              groupList(g).map((p) => {
                const fac = factionOf(g, p);
                return {
                  name: p.unit,
                  x: p.x,
                  y: p.y,
                  sprite: spriteUrl(p.unit, fac),
                  enemy: fac === "enemy",
                  faction: fac,
                  reinforcement: isReinforcementGroup(g),
                  selected: selected !== null && unitCovers(p, selected),
                  width: footprintOf(p)[0],
                  height: footprintOf(p)[1],
                };
              }),
            )
        : [],
      areas: onGround
        ? edit().triggers.flatMap((t, i) =>
            t.type === "area" && !hiddenTriggers.has(i)
              ? [{ x1: t.rect![0], y1: t.rect![1], x2: t.rect![2], y2: t.rect![3], selected: i === selectedTrigger }]
              : [],
          )
        : [],
      switches: onGround
        ? edit().triggers.flatMap((t, i) =>
            t.type === "switch" && !hiddenTriggers.has(i) ? [{ x: t.x!, y: t.y!, selected: i === selectedTrigger }] : [],
          )
        : [],
      markers: onGround
        ? edit().markers.map((m) => ({
            x: m.x,
            y: m.y,
            name: m.name,
            selected: selected?.x === m.x && selected.y === m.y,
          }))
        : [],
      teleporters: [
        ...edit().teleporters.flatMap((t, i) => [t.a, t.b].filter((s) => s.floor === floorIndex).map((s) => ({ ...s, pair: i + 1 }))),
        ...(pendingPad && pendingPad.floor === floorIndex ? [{ ...pendingPad, pair: edit().teleporters.length + 1 }] : []),
      ],
      blocks: edit().blocks.filter((b) => b.floor === floorIndex),
      selected,
      preview:
        preview ??
        (paletteMode === "raw" && stamp && tool === "brush" && hover
          ? {
              x1: hover.x,
              y1: hover.y,
              x2: Math.min(grid.width - 1, hover.x + stamp.width - 1),
              y2: Math.min(grid.height - 1, hover.y + stamp.height - 1),
            }
          : null),
      hover,
    });
    const at = hover ?? selected;
    const tile = at && at.x < grid.width && at.y < grid.height ? grid.tiles[at.y * grid.width + at.x] : null;
    status.textContent = [
      at && tile !== null ? `Cursor (${at.x}, ${at.y})  |  ${terminology(tile)}` : `${grid.width}×${grid.height}`,
      `Tool: ${TOOLS.find((t) => t.id === tool)!.title}`,
      isDirty(data.map) ? "Unsaved changes" : "Saved",
    ].join("  |  ");
  };
  const terminology = (tile: number) => `${terrainName(tile)} (tile ${tile})`;

  // ----- Panels -----
  const renderMapBar = () => {
    const map = data.map;
    const slot = map?.chapter?.rom_chapter;
    const mismatch = map && slot !== undefined && !tileset().custom && !tileset().chapters.includes(slot);
    mapBar.replaceChildren(
      el("span", { class: "fe-label" }, "Map"),
      el("strong", {}, map ? map.edit.name : "No map loaded"),
      map?.chapter ? feBadge(map.chapter.id.toUpperCase(), "flag") : "",
      isDirty(map) ? feBadge("UNSAVED", "enemy") : "",
      feButton("Load Map...", { variant: "default", icon: "folderOpen", onClick: openLoadModal }),
      feButton("New Map", { variant: "primary", icon: "map", onClick: openNewMapModal }),
      map ? feButton("Save", { variant: "gold", onClick: () => void save() }) : "",
      mismatch
        ? el("span", { class: "fe-warning" }, `ROM slot ${slot} cannot use this tileset: the build will fail.`)
        : "",
      data.buildError ? el("span", { class: "fe-warning" }, `Build failed: ${data.buildError}`) : "",
    );
  };

  const setFloor = (index: number) => {
    floorIndex = index;
    selected = null;
    persist();
    renderAll();
  };

  const addFloor = () => {
    const fill = brushes().find((b) => b.id === "plains")?.tiles[15] ?? 0;
    const { width, height } = floor().grid;
    mutate(() => {
      edit().floors.push({
        name: `Floor ${edit().floors.length}`,
        legend: {},
        grid: { width, height, tiles: Array<number>(width * height).fill(fill) },
      });
      floorIndex = edit().floors.length - 1;
    });
    persist();
  };

  const renderToolbar = () => {
    floorTabs.replaceChildren(
      ...edit().floors.map((f, i) => tab(f.name, i === floorIndex, () => setFloor(i))),
      tab("+ Floor", false, addFloor),
    );
    const overlay = (label: string, on: boolean, toggle: () => void) =>
      el("label", { class: "fe-check-row" }, el("input", { type: "checkbox", checked: on, onChange: toggle }), label);
    toolbar.replaceChildren(
      ...TOOLS.map((t) =>
        feButton("", {
          variant: "icon",
          icon: t.icon,
          title: t.title,
          active: t.id === tool,
          onClick: () => {
            tool = t.id;
            pendingPad = null;
            if (t.id === "unit") inspector = "Units";
            if (t.id === "trigger") inspector = "Triggers";
            persist();
            renderAll();
          },
        }),
      ),
      feButton("", { variant: "icon", icon: "undo", title: "Undo (Ctrl+Z)", disabled: !session().undo.length, onClick: () => void travel("undo").catch(fail) }),
      feButton("", { variant: "icon", icon: "redo", title: "Redo (Ctrl+Y)", disabled: !session().redo.length, onClick: () => void travel("redo").catch(fail) }),
      el("span", { style: "width: 8px;" }),
      overlay("Grid (G)", showGrid, () => ((showGrid = !showGrid), draw())),
      overlay("Triggers", showTriggers, () => ((showTriggers = !showTriggers), draw())),
      overlay("Markers", showMarkers, () => ((showMarkers = !showMarkers), draw())),
      overlay("Terrain (T)", showTerrain, () => ((showTerrain = !showTerrain), draw())),
      overlay("Animate Tiles", animate, () => {
        animate = !animate;
        savePaletteView();
        draw();
      }),
      el("span", { style: "width: 8px;" }),
      ...[1, 2, 3, 4].map((z) =>
        feButton(`${z}x`, {
          variant: "icon",
          active: z === zoom,
          onClick: () => {
            zoom = z;
            persist();
            renderAll();
          },
        }),
      ),
    );
  };

  const rawPalette = (): Child[] => {
    if (rawTile < 0) rawTile = brushes().find((b) => b.id === "plains")?.tiles[15] ?? 0;
    const image = sheet();
    const cellPx = 16 * sheetZoom;
    const dim = 512 * sheetZoom;
    const picker = el("canvas", {
      class: "fe-sprite fe-sheet",
      width: String(dim),
      height: String(dim),
      title: "Click a tile (or drag a box) to paint; right-click map to eyedrop/stamp",
    });
    let sheetStart: Cell | null = null;
    let sheetCur: Cell | null = null;
    const paintSheet = () => {
      const context = picker.getContext("2d")!;
      context.imageSmoothingEnabled = false;
      context.clearRect(0, 0, dim, dim);
      context.drawImage(image, 0, 0, dim, dim);
      if (sheetTerrain) {
        const terr = tileset().terrain;
        for (let ty = 0; ty < 32; ty++) {
          for (let tx = 0; tx < 32; tx++) {
            context.fillStyle = terrainColour(terr[ty * 32 + tx] ?? 0);
            context.fillRect(tx * cellPx, ty * cellPx, cellPx, cellPx);
          }
        }
      }
      if (sheetGrid) {
        context.strokeStyle = "rgba(255, 255, 255, 0.28)";
        context.lineWidth = 1;
        context.beginPath();
        for (let i = 1; i < 32; i++) {
          const p = i * cellPx + 0.5;
          context.moveTo(p, 0);
          context.lineTo(p, dim);
          context.moveTo(0, p);
          context.lineTo(dim, p);
        }
        context.stroke();
      }
      if (sheetStart && sheetCur) {
        const x1 = Math.min(sheetStart.x, sheetCur.x);
        const y1 = Math.min(sheetStart.y, sheetCur.y);
        const w = Math.abs(sheetCur.x - sheetStart.x) + 1;
        const h = Math.abs(sheetCur.y - sheetStart.y) + 1;
        context.fillStyle = "rgba(36, 184, 216, 0.25)";
        context.fillRect(x1 * cellPx, y1 * cellPx, w * cellPx, h * cellPx);
        context.strokeStyle = "#24b8d8";
        context.lineWidth = 2;
        context.strokeRect(x1 * cellPx + 1, y1 * cellPx + 1, w * cellPx - 2, h * cellPx - 2);
      } else {
        const sx = (rawTile >> 2) % 32;
        const sy = Math.floor((rawTile >> 2) / 32);
        const sw = stamp ? Math.min(stamp.width, 32 - sx) : 1;
        const sh = stamp ? Math.min(stamp.height, 32 - sy) : 1;
        if (stamp && (sw > 1 || sh > 1)) {
          context.fillStyle = "rgba(255, 232, 120, 0.2)";
          context.fillRect(sx * cellPx, sy * cellPx, sw * cellPx, sh * cellPx);
        }
        context.strokeStyle = "#ffe878";
        context.lineWidth = 2;
        context.strokeRect(sx * cellPx + 1, sy * cellPx + 1, sw * cellPx - 2, sh * cellPx - 2);
      }
    };
    if (image.complete) paintSheet();
    else image.addEventListener("load", paintSheet, { once: true });
    const scroller = el("div", { class: "fe-sheet-scroll" }, picker);
    scroller.addEventListener("scroll", () => {
      sheetScroll = scroller.scrollTop;
      sheetScrollX = scroller.scrollLeft;
      window.clearTimeout(sheetScrollTimer);
      sheetScrollTimer = window.setTimeout(() => root.isConnected && savePaletteView(), 150);
    });
    const sheetCell = (e: PointerEvent): Cell => {
      const r = picker.getBoundingClientRect();
      const scaleX = r.width ? dim / r.width : 1;
      const scaleY = r.height ? dim / r.height : 1;
      return {
        x: Math.max(0, Math.min(31, Math.floor(((e.clientX - r.left) * scaleX) / cellPx))),
        y: Math.max(0, Math.min(31, Math.floor(((e.clientY - r.top) * scaleY) / cellPx))),
      };
    };
    picker.addEventListener("pointerdown", (e) => {
      if (e.button !== 0) return;
      sheetStart = sheetCell(e);
      sheetCur = sheetStart;
      picker.setPointerCapture(e.pointerId);
      paintSheet();
    });
    picker.addEventListener("pointermove", (e) => {
      if (!sheetStart) return;
      const next = sheetCell(e);
      if (sheetCur && next.x === sheetCur.x && next.y === sheetCur.y) return;
      sheetCur = next;
      paintSheet();
    });
    picker.addEventListener("pointerup", (e) => {
      if (!sheetStart) return;
      const end = sheetCell(e);
      const x1 = Math.min(sheetStart.x, end.x);
      const y1 = Math.min(sheetStart.y, end.y);
      const x2 = Math.max(sheetStart.x, end.x);
      const y2 = Math.max(sheetStart.y, end.y);
      sheetStart = null;
      sheetCur = null;
      const w = x2 - x1 + 1;
      const h = y2 - y1 + 1;
      if (w === 1 && h === 1) {
        stamp = null;
        rawTile = (y1 * 32 + x1) * 4;
      } else {
        const tiles: number[] = [];
        for (let y = y1; y <= y2; y++) {
          for (let x = x1; x <= x2; x++) tiles.push((y * 32 + x) * 4);
        }
        stamp = { width: w, height: h, tiles };
        rawTile = tiles[0];
        showToast(`Selected ${w}×${h} tileset stamp`);
      }
      if (tool !== "rect" && tool !== "fill") tool = "brush";
      persist();
      renderAll();
    });
    const restoreSheetScroll = () => {
      scroller.scrollTop = sheetScroll;
      scroller.scrollLeft = sheetScrollX;
    };
    queueMicrotask(restoreSheetScroll);
    window.requestAnimationFrame(restoreSheetScroll);
    const controls = row(
      ...[1, 2, 3].map((z) =>
        feButton(`${z}x`, {
          variant: "icon",
          active: z === sheetZoom,
          title: `Tileset zoom ${z}x`,
          onClick: () => {
            sheetZoom = z;
            savePaletteView();
            renderPalette();
          },
        }),
      ),
      el(
        "label",
        { class: "fe-check-row", style: "margin-left: 4px; font-size: 13px;" },
        el("input", {
          type: "checkbox",
          checked: sheetGrid,
          onChange: () => {
            sheetGrid = !sheetGrid;
            savePaletteView();
            renderPalette();
          },
        }),
        "Grid",
      ),
      el(
        "label",
        { class: "fe-check-row", style: "margin-left: 4px; font-size: 13px;" },
        el("input", {
          type: "checkbox",
          checked: sheetTerrain,
          onChange: () => {
            sheetTerrain = !sheetTerrain;
            savePaletteView();
            renderPalette();
          },
        }),
        "Terrain",
      ),
    );
    const info = stamp
      ? row(feBadge(`${stamp.width}×${stamp.height} STAMP`, "saphryn"), feButton("1×1", { variant: "icon", title: "Clear multi-tile stamp", onClick: () => ((stamp = null), renderAll()) }))
      : row(metatile(image, rawTile), note(terminology(rawTile)));
    return [controls, scroller, info, note("Right-click map to eyedrop; right-click drag to copy a multi-tile stamp.")];
  };

  const renderPalette = () => {
    const image = sheet();
    const mode = (id: typeof paletteMode, label: string) =>
      tab(label, paletteMode === id, () => {
        paletteMode = id;
        if (id === "terrain") stamp = null;
        savePaletteView();
        renderPalette();
      });
    const body: Child[] =
      paletteMode === "raw"
        ? rawPalette()
        : [
            ...brushes().map((b) =>
              el(
                "button",
                {
                  type: "button",
                  class: b.id === brushId ? "fe-unit-card fe-brush is-selected" : "fe-unit-card fe-brush",
                  onClick: () => {
                    brushId = b.id;
                    stamp = null;
                    if (tool !== "rect" && tool !== "fill") tool = "brush";
                    persist();
                    renderAll();
                  },
                },
                metatile(image, b.tiles[b.id === "road" || b.id === "river" ? 10 : 15]),
                el("span", {}, b.name),
              ),
            ),
            note("Painting resolves corners, edges and junctions with the 4 neighbours."),
          ];
    palette.replaceChildren(el("div", { class: "fe-tabs" }, mode("terrain", "Terrain"), mode("raw", "Raw Tiles")), ...(body as Node[]));
  };

  const removeButton = (onClick: () => void) => feButton("✕", { variant: "danger", title: "Remove", onClick });

  const unitCard = (name: string, placement: Placement, index: number, autoExpand = false) => {
    const enemy = isEnemyUnit(name, placement);
    const faction = placement.faction ?? data.units.units[placement.unit]?.faction ?? (name === "player" ? "player" : "enemy");
    const reinforce = isReinforcementGroup(name);
    const drops = Boolean(placement.drop || data.units.units[placement.unit]?.drop);
    const tmpl = data.units.units[placement.unit];
    const unitClass = data.catalog.classes.find((c) => c.id === tmpl?.class);
    const charInfo = data.catalog.characters.find((c) => c.id === tmpl?.character);
    const effectiveLevel = placement.level ?? tmpl?.level ?? 1;
    const hasBonuses = Boolean(placement.bonuses && Object.values(placement.bonuses).some((v) => v && v !== 0));
    const unitKey = `${name}:${index}`;
    const isExpanded = autoExpand || expandedUnits.has(unitKey);
    const isAtCursor = selected !== null && unitCovers(placement, selected);

    const coordinate = (axis: "x" | "y") => {
      const node = input(
        placement[axis],
        (v) => {
          const side = axis === "x" ? 0 : 1;
          const { grid } = edit().floors[0];
          const next = clampAnchor(Math.round(Number(v)) || 0, footprintOf(placement)[side], side ? grid.height : grid.width);
          mutate(() => {
            placement[axis] = next;
            selected = { x: placement.x, y: placement.y };
          });
        },
        "number",
      );
      node.classList.add("fe-coord");
      node.title = axis.toUpperCase();
      return node;
    };

    const levelInput = input(
      effectiveLevel,
      (v) => {
        const next = Math.min(20, Math.max(1, Math.round(Number(v)) || 1));
        mutate(() => {
          if (tmpl && next === tmpl.level) delete placement.level;
          else placement.level = next;
        });
      },
      "number",
    );
    levelInput.classList.add("fe-coord");

    const dropCheck = el("input", { type: "checkbox" });
    dropCheck.checked = Boolean(placement.drop);
    dropCheck.addEventListener("change", () => {
      mutate(() => {
        if (dropCheck.checked) placement.drop = true;
        else delete placement.drop;
      });
    });

    const bonusInputs = BONUS_KEYS.map((stat) => {
      const val = placement.bonuses?.[stat] ?? 0;
      const box = input(
        val,
        (raw) => {
          const num = Math.max(-30, Math.min(30, Math.round(Number(raw)) || 0));
          mutate(() => {
            const next = { ...(placement.bonuses ?? {}) };
            if (num === 0) delete next[stat];
            else next[stat] = num;
            if (Object.keys(next).length) placement.bonuses = next;
            else delete placement.bonuses;
          });
        },
        "number",
      );
      return el("div", { class: "fe-bonus-cell" }, el("label", {}, stat), box);
    });

    const invItems = (tmpl?.items ?? []).map((itemKey) => {
      const itemId = data.items.items[itemKey]?.id;
      const itemInfo = data.catalog.items.find((i) => i.id === itemId);
      return el(
        "span",
        { class: "showcase-row", style: "gap: 4px; font-size: 12px;" },
        itemId ? el("img", { class: "fe-sprite", src: assetUrl.itemIcon(itemId), width: "16", height: "16", alt: "" }) : null,
        itemInfo?.name ?? itemKey,
      );
    });

    const cardClass = [
      "fe-unit-accordion",
      faction === "npc" ? "fe-unit-accordion--npc" : enemy ? "fe-unit-accordion--enemy" : "",
      isAtCursor ? "is-selected" : "",
    ]
      .filter(Boolean)
      .join(" ");

    const header = el(
      "div",
      {
        class: "fe-unit-accordion__header",
        style: reinforce ? "opacity: 0.88;" : undefined,
        onClick: (e) => {
          if ((e.target as HTMLElement).closest("button")) return;
          if (!autoExpand) {
            if (expandedUnits.has(unitKey)) expandedUnits.delete(unitKey);
            else expandedUnits.add(unitKey);
          }
          selected = { x: placement.x, y: placement.y };
          renderAll();
        },
      },
      sprite(placement.unit, faction),
      el(
        "div",
        { class: "fe-unit-accordion__title" },
        row(
          el("strong", {}, placement.unit),
          el("span", { style: "font-size: 12px; color: var(--fe-gold-bright);" }, `Lv.${effectiveLevel}`),
          reinforce ? feBadge("REINFORCE", "saphryn") : null,
          drops ? feBadge("DROP", "npc") : null,
          hasBonuses ? feBadge("BONUS", "flag") : null,
        ),
        el(
          "div",
          { class: "fe-unit-accordion__sub" },
          `${charInfo?.name ?? `Char #${tmpl?.character ?? "?"}`} • ${unitClass?.name ?? `Class #${tmpl?.class ?? "?"}`} • (${placement.x}, ${placement.y})`,
        ),
      ),
      row(
        !autoExpand ? el("span", { style: "font-size: 12px; color: var(--fe-text-dim);" }, isExpanded ? "▾" : "▸") : null,
        removeButton(() => mutate(() => removeUnit(name, placement))),
      ),
    );

    const body = isExpanded
      ? el(
          "div",
          { class: "fe-unit-accordion__body" },
          row(
            el("span", { class: "fe-label", style: "margin: 0;" }, "Class:"),
            el("span", { style: "font-size: 13px;" }, unitClass ? `${unitClass.name} (#${unitClass.id})` : "Unknown"),
            unitClass && ctx.editClass
              ? feButton("Edit Class →", {
                  variant: "primary",
                  onClick: () => ctx.editClass!(unitClass.id),
                })
              : null,
          ),
          row(
            el("span", { class: "fe-label", style: "margin: 0;" }, "Faction:"),
            select(
              [
                ["player", "Player (Blue)"],
                ["npc", "NPC (Green)"],
                ["enemy", "Enemy (Red)"],
              ],
              faction,
              (v) =>
                mutate(() => {
                  const next = v as "player" | "enemy" | "npc";
                  const defaultFac = data.units.units[placement.unit]?.faction ?? (name === "player" ? "player" : "enemy");
                  if (next === defaultFac) delete placement.faction;
                  else placement.faction = next;
                }),
            ),
          ),
          row(
            el("span", { class: "fe-label", style: "margin: 0;" }, "Pos:"),
            el("span", { style: "font-size: 12px; color: var(--fe-text-dim);" }, "X"),
            coordinate("x"),
            el("span", { style: "font-size: 12px; color: var(--fe-text-dim);" }, "Y"),
            coordinate("y"),
          ),
          row(
            el("span", { class: "fe-label", style: "margin: 0;" }, "Map Level:"),
            levelInput,
            tmpl && placement.level !== undefined ? note(`(template: ${tmpl.level})`) : null,
          ),
          el("label", { class: "fe-check-row", style: "font-size: 12px;" }, dropCheck, "Drop last item on defeat"),
          el(
            "div",
            { class: "showcase-col", style: "gap: 4px;" },
            el("div", { class: "fe-label", style: "margin: 0;" }, "Map Stat Bonuses"),
            el("div", { class: "fe-bonus-grid" }, ...bonusInputs),
          ),
          invItems.length
            ? el(
                "div",
                { class: "showcase-col", style: "gap: 4px;" },
                el("div", { class: "fe-label", style: "margin: 0;" }, "Inventory"),
                el("div", { class: "showcase-row", style: "gap: 8px; flex-wrap: wrap;" }, ...invItems),
              )
            : null,
        )
      : null;

    return el("div", { class: cardClass }, header, body);
  };

  const selectionPanel = (): Child[] => {
    const { grid } = floor();
    if (!selected || selected.x >= grid.width || selected.y >= grid.height) {
      return [note("Use the Select tool and click a tile.")];
    }
    const at = selected.y * grid.width + selected.x;
    const tile = grid.tiles[at];
    const triggers = floorIndex === 0 ? edit().triggers.filter((t) => covers(t, selected!)) : [];
    return [
      el("div", { class: "fe-label" }, `Tile (${selected.x}, ${selected.y})`),
      row(metatile(sheet(), tile, 48), el("div", {}, terrainName(tile))),
      field(
        "Tile value",
        input(tile, (v) => mutate(() => (grid.tiles[at] = Math.min(1023, Math.max(0, Number(v) >> 2)) * 4)), "number"),
      ),
      ...unitsAt(selected).flatMap(({ group: g, p }) => [
        feBadge(
          g === "player" ? "PLAYER" : isReinforcementGroup(g) ? `REINFORCE: ${g}` : `START: ${g}`,
          g === "player" ? "player" : isReinforcementGroup(g) ? "saphryn" : "enemy",
        ),
        unitCard(g, p, groupList(g).indexOf(p), true),
      ]),
      ...triggers.map((t) => triggerRow(t)),
    ];
  };

  const newUnitModal = () => {
    const enemy = group !== "player";
    const key = input(enemy ? "soldier" : "hero");
    const faction = enemy ? "enemy" : "player";
    const unitClass = feIconSelect({
      options: data.catalog.classes.map((c) => ({
        value: String(c.id),
        label: c.name,
        meta: `#${c.id}`,
        iconUrl: c.spriteId !== undefined ? assetUrl.mapSprite(c.spriteId, faction, data.slug) : undefined,
      })),
      value: enemy ? "63" : "2",
      iconScale: 2,
      onChange: () => preview(),
    });
    const generic: Array<[string, string]> = [["128", "Generic (128)"]];
    const character = select(
      [...generic, ...data.catalog.characters.filter((c) => c.id !== 128).map((c): [string, string] => [String(c.id), `${c.id} — ${c.name}`])],
      enemy ? "128" : "1",
      () => undefined,
    );
    const level = input(1, undefined, "number");
    const slotControls = [0, 1, 2, 3].map((idx) => {
      const sel = select(
        [["", idx === 0 ? "(no weapon)" : "(empty)"], ...data.catalog.items.filter((i) => i.id < 0xbd).map((i): [string, string] => [String(i.id), i.name ?? `Item ${i.id}`])],
        "",
        () => undefined,
      );
      const uses = input("", undefined, "number");
      uses.placeholder = "Full";
      uses.style.width = "64px";
      return { sel, uses };
    });
    const shown = el("span", { class: "fe-sprite-box" });
    const preview = () => {
      const spriteId = data.catalog.classes.find((c) => c.id === Number(unitClass.getValue()))?.spriteId;
      shown.replaceChildren(
        spriteId === undefined ? "" : el("img", { class: "fe-sprite", src: assetUrl.mapSprite(spriteId, enemy ? "enemy" : "player", data.slug), alt: "" }),
      );
    };
    preview();
    const create = async () => {
      const name = key.value.trim().toLowerCase().replace(/[^a-z0-9]+/g, "_");
      if (!name || data.units.units[name]) throw new Error("Unit keys must be new and non-empty");
      const items: string[] = [];
      const itemUses: Record<string, number> = {};
      for (const { sel, uses } of slotControls) {
        if (!sel.value) continue;
        const id = Number(sel.value);
        let item = Object.keys(data.items.items).find((k) => data.items.items[k].id === id);
        if (!item) {
          const label = data.catalog.items.find((i) => i.id === id)?.name ?? "";
          item = label.toLowerCase().replace(/[^a-z0-9]+/g, "_") || `item_${id}`;
          if (data.items.items[item]) item = `item_${id}`;
          data.items = await api.putItems(data.slug, { format: 1, items: { ...data.items.items, [item]: { id } } });
        }
        const slotIdx = items.length;
        items.push(item);
        const u = Number(uses.value);
        if (uses.value.trim() !== "" && Number.isInteger(u) && u >= 1 && u <= 255) {
          itemUses[String(slotIdx)] = u;
        }
      }
      const portraitId = data.catalog.characters.find((c) => c.id === Number(character.value))?.portraitId;
      const unit = {
        character: Number(character.value),
        class: Number(unitClass.getValue()),
        level: Math.min(20, Math.max(1, Math.round(Number(level.value)) || 1)),
        items,
        ...(Object.keys(itemUses).length ? { itemUses } : {}),
        ...(!enemy && portraitId && portraitId < 256 ? { portrait: portraitId } : {}),
      };
      data.units = await api.putUnits(data.slug, { format: 1, units: { ...data.units.units, [name]: unit } });
      template = name;
      renderAll();
    };
    showConfirmModal(
      "New Unit Template",
      [
        el(
          "div",
          { class: "showcase-col", style: "gap: 8px;" },
          row(shown, el("span", {}, enemy ? "Enemy unit" : "Player unit")),
          field("Key", key),
          field("Class", unitClass.element),
          field("Character", character),
          field("Level", level),
          ...slotControls.map(({ sel, uses }, idx) => field(`Item ${idx + 1} / Uses`, row(sel, uses))),
        ),
      ],
      { onOkay: () => void create().catch(fail) },
    );
  };

  const addWave = () => {
    let n = 1;
    while (edit().waves[`wave${n}`]) n++;
    const name = input(`wave${n}`);
    let waveFac: "enemy" | "npc" | "player" = "enemy";
    const factionSel = select(
      [
        ["enemy", "Enemy (Red)"],
        ["npc", "NPC (Green)"],
        ["player", "Player (Blue)"],
      ],
      waveFac,
      (v) => (waveFac = v as "enemy" | "npc" | "player"),
    );
    const isStart = el("input", { type: "checkbox" });
    showConfirmModal(
      "New Unit Wave",
      [
        field("Wave name", name),
        field("Faction", factionSel),
        el("label", { class: "fe-check-row", style: "margin-top: 8px;" }, isStart, "Starting wave (opaque, present on turn 1)"),
      ],
      {
        onOkay: () => {
          const key = name.value.trim();
          if (!key || key === "player" || edit().waves[key]) return showToast("Wave names must be new", "danger");
          mutate(() => {
            edit().waves[key] = [];
            waveFactions.set(key, waveFac);
            if (isStart.checked && !edit().startingWaves.includes(key)) edit().startingWaves.push(key);
            group = key;
          });
        },
      },
    );
  };

  const unitsPanel = (): Child[] => {
    if (!groups().includes(group)) group = "player";
    const templates = Object.keys(data.units.units);
    return [
      field(
        "Place into",
        row(
          select(groups().map((g) => [g, g === "player" ? "Player starting units" : `Wave: ${g}`]), group, (v) => {
            group = v;
            renderInspector();
          }),
          feButton("Edit Wave →", {
            variant: "primary",
            title: `Open "${group}" in the Waves tab`,
            onClick: () => {
              inspector = "Waves";
              renderInspector();
              const hdr = inspectorBody.querySelector(`[data-wave="${CSS.escape(group)}"]`);
              hdr?.scrollIntoView({ block: "nearest" });
            },
          }),
        ),
      ),
      row(feButton("+ Wave", { onClick: addWave }), feButton("+ New Unit", { variant: "gold", onClick: newUnitModal })),
      el("div", { class: "fe-label" }, "Unit templates"),
      el(
        "div",
        { class: "fe-sprite-grid" },
        ...templates.map((key) =>
          el(
            "button",
            {
              type: "button",
              class: key === template ? "fe-sprite-pick is-selected" : "fe-sprite-pick",
              title: key,
              onClick: () => {
                template = key;
                tool = "unit";
                persist();
                renderAll();
              },
            },
            sprite(key, waveFactionOf(group)),
          ),
        ),
      ),
      templates.length ? note(`Unit tool places "${template}". Drag to move, right-click to remove.`) : note("No unit templates yet."),
    ];
  };

  const wavesPanel = (): Child[] => {
    if (!groups().includes(group)) group = "player";
    return [
      row(feButton("+ Wave", { variant: "gold", onClick: addWave })),
      ...groups().flatMap((g) => {
        const list = groupList(g);
        const visible = !hiddenWaves.has(g);
        const visBox = el("input", { type: "checkbox", title: "Show/hide this wave on the map canvas" });
        visBox.checked = visible;
        visBox.addEventListener("change", () => {
          if (visBox.checked) hiddenWaves.delete(g);
          else hiddenWaves.add(g);
          renderAll();
        });
        return [
          el(
            "div",
            { class: "fe-wave-header", "data-wave": g },
            el(
              "div",
              { class: "showcase-col", style: "gap: 4px; flex: 1; min-width: 0;" },
              row(
                el("label", { class: "fe-check-row", style: "margin: 0;" }, visBox),
                feBadge(
                  g === "player"
                    ? `PLAYER (${list.length})`
                    : isReinforcementGroup(g)
                      ? `REINFORCE: ${g} (${list.length})`
                      : `START: ${g} (${list.length})`,
                  g === "player"
                    ? "player"
                    : waveFactionOf(g) === "npc"
                      ? "npc"
                      : waveFactionOf(g) === "player"
                        ? "player"
                        : isReinforcementGroup(g)
                          ? "saphryn"
                          : "enemy",
                ),
              ),
              g !== "player"
                ? (() => {
                    const facSel = select(
                      [
                        ["enemy", "Red"],
                        ["npc", "Green"],
                        ["player", "Blue"],
                      ],
                      waveFactionOf(g),
                      (v) =>
                        mutate(() => {
                          const next = v as "enemy" | "npc" | "player";
                          waveFactions.set(g, next);
                          for (const p of groupList(g)) {
                            if (next === "enemy") delete p.faction;
                            else p.faction = next;
                          }
                        }),
                    );
                    facSel.style.width = "auto";
                    facSel.style.padding = "2px 6px";
                    facSel.style.fontSize = "11px";
                    return row(
                      facSel,
                      feButton(isReinforcementGroup(g) ? "Mk Start" : "Mk Reinf", {
                        variant: "icon",
                        title: "Toggle between starting wave (opaque) and reinforcement wave (semi-transparent)",
                        onClick: () =>
                          mutate(() => {
                            const listStart = edit().startingWaves;
                            const idx = listStart.indexOf(g);
                            if (idx >= 0) listStart.splice(idx, 1);
                            else listStart.push(g);
                          }),
                      }),
                    );
                  })()
                : null,
            ),
            g !== "player"
              ? removeButton(() =>
                  mutate(() => {
                    delete edit().waves[g];
                    edit().startingWaves = edit().startingWaves.filter((w) => w !== g);
                  }),
                )
              : null,
          ),
          list.length ? null : note("Empty: a script that loads an empty group will not build."),
          ...list.map((p, idx) => unitCard(g, p, idx, false)),
        ];
      }),
    ];
  };

  const triggerRow = (t: Trigger) => {
    const index = edit().triggers.indexOf(t);
    const where = t.type === "area" ? `(${t.rect![0]},${t.rect![1]})–(${t.rect![2]},${t.rect![3]})` : `(${t.x},${t.y})`;
    const isSelected = index === selectedTrigger;
    const isVisible = !hiddenTriggers.has(index);
    const visBox = el("input", { type: "checkbox", title: "Show/hide this trigger on the map canvas" });
    visBox.checked = isVisible;
    visBox.addEventListener("change", (e) => {
      e.stopPropagation();
      if (visBox.checked) hiddenTriggers.delete(index);
      else hiddenTriggers.add(index);
      renderAll();
    });

    const header = el(
      "div",
      {
        class: "fe-unit-accordion__header",
        onClick: (e) => {
          if ((e.target as HTMLElement).closest("button, input, label")) return;
          selectedTrigger = isSelected ? -1 : index;
          setFloor(0);
        },
      },
      el("label", { class: "fe-check-row", style: "margin: 0;" }, visBox),
      el(
        "div",
        { class: "fe-unit-accordion__title" },
        row(
          feBadge(t.type === "area" ? "AREA" : "LOCA", t.type === "area" ? "area" : "loca"),
          el("strong", {}, t.script || "(no script)"),
          t.stopOnEntry ? feBadge("INTERCEPT", "enemy") : null,
        ),
        el(
          "div",
          { class: "fe-unit-accordion__sub" },
          `${where} • flag: ${t.flag} (${edit().flags[t.flag] ?? "?"})`,
        ),
      ),
      row(
        el("span", { style: "font-size: 12px; color: var(--fe-text-dim);" }, isSelected ? "▾" : "▸"),
        removeButton(() =>
          mutate(() => {
            edit().triggers.splice(index, 1);
            hiddenTriggers.clear();
            selectedTrigger = -1;
          }),
        ),
      ),
    );

    const maxX = edit().floors[0].grid.width - 1;
    const maxY = edit().floors[0].grid.height - 1;
    const coord = (val: number, max: number, set: (n: number) => void) => {
      const box = input(val, (raw) => mutate(() => set(Math.min(max, Math.max(0, Math.round(Number(raw)) || 0)))), "number");
      box.classList.add("fe-coord");
      return box;
    };

    const ensureFlag = (name: string) => {
      const clean = name.trim();
      if (!clean) return;
      if (!(clean in edit().flags)) {
        const used = new Set(Object.values(edit().flags));
        let id = 8;
        while (used.has(id)) id++;
        if (id <= 39) edit().flags[clean] = id;
      }
      t.flag = clean;
    };

    const interceptCheck = el("input", { type: "checkbox" });
    interceptCheck.checked = Boolean(t.stopOnEntry);
    interceptCheck.addEventListener("change", () => {
      mutate(() => {
        if (interceptCheck.checked) t.stopOnEntry = true;
        else delete t.stopOnEntry;
      });
    });

    const scriptOptions = (currentVal: string) => {
      const seen = new Set<string>();
      const opts: Array<{ value: string; label: string; meta?: string }> = [];
      for (const fn of data.scriptFunctions) {
        if (seen.has(fn.name)) continue;
        seen.add(fn.name);
        opts.push({ value: fn.name, label: fn.name, meta: fn.file });
      }
      for (const key of Object.keys(edit().scripts)) {
        if (seen.has(key)) continue;
        seen.add(key);
        opts.push({ value: key, label: key, meta: "JSON script" });
      }
      if (currentVal && !seen.has(currentVal)) {
        opts.unshift({ value: currentVal, label: currentVal, meta: "custom" });
      }
      return opts;
    };

    const scriptPicker = feIconSelect({
      options: scriptOptions(t.script),
      value: t.script,
      placeholder: "Search scripts…",
      onChange: (v) => mutate(() => (t.script = v)),
    });
    const scriptFile =
      data.scriptFunctions.find((fn) => fn.name === t.script)?.file ??
      session().chapter?.id ??
      data.scriptFunctions[0]?.file ??
      null;

    const body = isSelected
      ? el(
          "div",
          { class: "fe-unit-accordion__body" },
          field(
            "Script",
            el(
              "div",
              { class: "showcase-col", style: "gap: 4px;" },
              scriptPicker.element,
              scriptFile && ctx.editScript
                ? feButton(`Edit Script (${scriptFile}) →`, {
                    variant: "primary",
                    onClick: () => ctx.editScript!(scriptFile),
                  })
                : null,
            ),
          ),
          field("Flag", input(t.flag, (v) => mutate(() => ensureFlag(v)))),
          t.type === "area"
            ? el(
                "div",
                { class: "showcase-col", style: "gap: 4px;" },
                el("div", { class: "fe-label", style: "margin: 0;" }, "Rect Bounds"),
                row(
                  el("span", { style: "font-size: 12px; color: var(--fe-text-dim); width: 22px;" }, "X1"),
                  coord(t.rect![0], maxX, (n) => (t.rect = [Math.min(n, t.rect![2]), t.rect![1], Math.max(n, t.rect![2]), t.rect![3]])),
                  el("span", { style: "font-size: 12px; color: var(--fe-text-dim); width: 22px;" }, "Y1"),
                  coord(t.rect![1], maxY, (n) => (t.rect = [t.rect![0], Math.min(n, t.rect![3]), t.rect![2], Math.max(n, t.rect![3])])),
                ),
                row(
                  el("span", { style: "font-size: 12px; color: var(--fe-text-dim); width: 22px;" }, "X2"),
                  coord(t.rect![2], maxX, (n) => (t.rect = [Math.min(t.rect![0], n), t.rect![1], Math.max(t.rect![0], n), t.rect![3]])),
                  el("span", { style: "font-size: 12px; color: var(--fe-text-dim); width: 22px;" }, "Y2"),
                  coord(t.rect![3], maxY, (n) => (t.rect = [t.rect![0], Math.min(t.rect![1], n), t.rect![2], Math.max(t.rect![1], n)])),
                ),
                el(
                  "label",
                  { class: "fe-check-row", style: "font-size: 12px; margin-top: 4px;" },
                  interceptCheck,
                  "Stop unit mid-move on entry (intercept & end turn)",
                ),
              )
            : row(
                el("span", { class: "fe-label", style: "margin: 0;" }, "Tile:"),
                coord(t.x!, maxX, (n) => (t.x = n)),
                coord(t.y!, maxY, (n) => (t.y = n)),
              ),
        )
      : null;

    return el(
      "div",
      { class: isSelected ? "fe-unit-accordion is-selected" : "fe-unit-accordion" },
      header,
      body,
    );
  };

  const triggersPanel = (): Child[] => {
    const suggest = (id: string, values: string[], value: string, set: (v: string) => void) => {
      const node = input(value, set);
      node.setAttribute("list", id);
      return el("div", {}, node, el("datalist", { id }, ...values.map((v) => el("option", { value: v }))));
    };
    return [
      field(
        "New trigger type",
        select(
          [["area", "AREA — a unit ends its move inside"], ["switch", "LOCA — Visit a house/village"]],
          triggerType,
          (v) => (triggerType = v as typeof triggerType),
        ),
      ),
      field("Flag (fires once)", suggest("fe-flags", Object.keys(edit().flags), triggerFlag, (v) => (triggerFlag = v))),
      field("Script", suggest("fe-scripts", Object.keys(edit().scripts), triggerScript, (v) => (triggerScript = v))),
      row(
        feButton("+ Draw Trigger", {
          variant: "gold",
          icon: "trigger",
          onClick: () => {
            tool = "trigger";
            setFloor(0);
            showToast("Drag on the map to place the trigger");
          },
        }),
        feButton(showTriggers ? "Hide All" : "Show All", {
          onClick: () => {
            showTriggers = !showTriggers;
            if (showTriggers) hiddenTriggers.clear();
            renderAll();
          },
        }),
      ),
      ...edit().triggers.map((t) => triggerRow(t)),
      el("div", { class: "fe-label" }, "Markers (named coordinates for RPGScript)"),
      ...(edit().markers.length
        ? edit().markers.map((m, i) =>
            el(
              "div",
              { class: "fe-script-step", style: "gap: 6px; align-items: center;" },
              el(
                "button",
                {
                  type: "button",
                  class: "fe-btn fe-btn--icon",
                  title: "Select marker on map",
                  onClick: () => {
                    selected = { x: m.x, y: m.y };
                    renderAll();
                  },
                },
                `(${m.x},${m.y})`,
              ),
              el("strong", { style: "flex: 1; font-size: 13px; color: var(--fe-saphryn);" }, m.name),
              removeButton(() => mutate(() => edit().markers.splice(i, 1))),
            ),
          )
        : [note("Use the Marker tool (N) to place named coordinates on the map.")]),
      el("div", { class: "fe-label" }, "Teleporters & push blocks"),
      ...edit().teleporters.map((t, i) =>
        el(
          "div",
          { class: "fe-script-step" },
          el("span", {}, `Pair ${i + 1}: F${t.a.floor} (${t.a.x},${t.a.y}) ↔ F${t.b.floor} (${t.b.x},${t.b.y})`),
          removeButton(() => mutate(() => edit().teleporters.splice(i, 1))),
        ),
      ),
      ...edit().blocks.map((b, i) =>
        el(
          "div",
          { class: "fe-script-step" },
          el("span", {}, `Block: F${b.floor} (${b.x},${b.y})`),
          removeButton(() => mutate(() => edit().blocks.splice(i, 1))),
        ),
      ),
      note("Teleporters and blocks are saved with the map; the ROM build ignores them until HACK-02."),
    ];
  };

  /** Resize the current floor, dropping or clipping whatever falls outside it. */
  const resize = (width: number, height: number) => {
    const fill = brushes().find((b) => b.id === "plains")?.tiles[15] ?? 0;
    const fits = (p: { x: number; y: number }) => p.x < width && p.y < height;
    mutate(() => {
      const e = edit();
      floor().grid = resizeGrid(floor().grid, width, height, fill);
      const kept = (s: Spot) => s.floor !== floorIndex || fits(s);
      e.teleporters = e.teleporters.filter((t) => kept(t.a) && kept(t.b));
      e.blocks = e.blocks.filter(kept);
      if (floorIndex !== 0) return;
      e.player = e.player.filter(fits);
      for (const name of Object.keys(e.waves)) e.waves[name] = e.waves[name].filter(fits);
      e.triggers = e.triggers.filter((t) =>
        t.type === "area" ? t.rect![0] < width && t.rect![1] < height : fits({ x: t.x!, y: t.y! }),
      );
      for (const t of e.triggers) {
        if (t.type === "area") t.rect = [t.rect![0], t.rect![1], Math.min(t.rect![2], width - 1), Math.min(t.rect![3], height - 1)];
      }
      for (const step of Object.values(e.scripts).flat()) {
        const camera = step.camera as [number, number] | undefined;
        if (camera) step.camera = [Math.min(camera[0], width - 1), Math.min(camera[1], height - 1)];
      }
    });
    selected = null;
    selectedTrigger = -1;
    pendingPad = null;
    renderAll();
  };

  const openChangeTilesetModal = () => {
    let chosen: TilesetInfo = tileset();
    const slot = session().chapter?.rom_chapter;
    const warn = el("p", { style: "margin: 0 0 8px; font-size: 13px;" }, "Tile numbers stay the same, so the map may look different until repainted (Undo restores it).");
    const slotWarn = el("p", { style: "margin: 0 0 8px; font-size: 13px; color: var(--fe-gold-bright);" });
    const updateWarn = () => {
      const locked = slot !== undefined && !chosen.custom && !chosen.chapters.includes(slot);
      slotWarn.textContent = locked
        ? `Note: ${session().chapter!.id} uses ROM chapter slot ${slot}, which keeps its own tileset.`
        : "";
    };
    updateWarn();
    const picker = feTilesetPicker({
      slug: data.slug,
      tilesets: data.tilesets,
      selectedId: chosen.id,
      onSelect: (t) => {
        chosen = t;
        updateWarn();
      },
    });
    showConfirmModal("Change Tileset / Palette", [warn, slotWarn, picker], {
      size: "large",
      onOkay: () => {
        if (chosen.id === tileset().id) return;
        const ids = { obj1: chosen.obj1, obj2: chosen.obj2, palette: chosen.palette, config: chosen.config };
        void loadBrushes(data, ids)
          .then(() => mutate(() => (edit().tileset = ids)))
          .catch(fail);
      },
    });
  };

  const openNewMapModal = () => {
    const go = () => {
      const nameInput = input("New Map");
      const widthInput = input(15, undefined, "number");
      const heightInput = input(12, undefined, "number");
      let chosen: TilesetInfo = data.tilesets[0];
      const picker = feTilesetPicker({
        slug: data.slug,
        tilesets: data.tilesets,
        selectedId: chosen.id,
        onSelect: (t) => {
          chosen = t;
        },
      });
      showConfirmModal(
        "New Map",
        [
          field("Map name", nameInput),
          row(field("Width (15–64)", widthInput), field("Height (10–64)", heightInput)),
          el("div", { class: "fe-label", style: "margin-top: 8px;" }, "Tileset / Palette"),
          picker,
        ],
        {
          size: "large",
          onOkay: () => {
            const w = Math.round(Number(widthInput.value));
            const h = Math.round(Number(heightInput.value));
            const name = nameInput.value.trim() || "New Map";
            if (!(w >= 15 && w <= 64 && h >= 10 && h <= 64)) {
              showToast("Maps must be 15×10 to 64×64", "danger");
              return;
            }
            void (async () => {
              const id = `map_${Date.now().toString(36)}`;
              const ids = { obj1: chosen.obj1, obj2: chosen.obj2, palette: chosen.palette, config: chosen.config };
              const fill = (await loadBrushes(data, ids)).find((b) => b.id === "plains")?.tiles[15] ?? 0;
              const grid = { width: w, height: h, tiles: Array<number>(w * h).fill(fill) };
              await api.putDocument(data.slug, "maps", id, { id, name, tileset: ids, ...encodeGrid(grid) });
              data.catalog.maps.push({ id });
              data.folders.push({ id, name, kind: "asset", parentId: null });
              await api.putFolders(data.slug, { maps: data.folders });
              await show(id);
              showToast(`Created map "${name}" (${w}×${h})`, "success");
            })().catch(fail);
          },
        },
      );
    };
    if (!isDirty(data.map)) return go();
    showConfirmModal("Discard Unsaved Changes?", [el("p", {}, `${data.map!.edit.name} has unsaved edits.`)], { onOkay: go });
  };

  const metaPanel = (): Child[] => {
    const { grid } = floor();
    const width = input(grid.width, undefined, "number");
    const height = input(grid.height, undefined, "number");
    const curTileset = tileset();
    const apply = () => {
      const w = Math.round(Number(width.value));
      const h = Math.round(Number(height.value));
      if (!(w >= 15 && w <= 64 && h >= 10 && h <= 64)) return showToast("Maps must be 15×10 to 64×64", "danger");
      if (w === grid.width && h === grid.height) return;
      if (w >= grid.width && h >= grid.height) return resize(w, h);
      showConfirmModal(
        "Shrink Map?",
        [el("p", {}, `Resize ${grid.width}×${grid.height} to ${w}×${h}? Tiles, units and triggers outside the new size are removed.`)],
        { onOkay: () => resize(w, h) },
      );
    };
    return [
      field("Map name", input(edit().name, (v) => mutate(() => (edit().name = v.trim() || session().id)))),
      row(field("Width", width), field("Height", height)),
      feButton("Resize Floor", { onClick: apply }),
      el("div", { class: "fe-label" }, "Tileset / Palette"),
      el(
        "div",
        { class: "fe-tileset-current" },
        feTilesetPreview(curTileset.id, 160, 80, data.slug),
        row(
          el("strong", { style: "font-size: 13px;" }, curTileset.name ?? `Tileset ${curTileset.id} (Pal ${curTileset.palette})`),
          feButton("Change Tileset", { variant: "primary", onClick: openChangeTilesetModal }),
        ),
      ),
      el("div", { class: "fe-label" }, "Floors"),
      ...edit().floors.map((f, i) =>
        row(
          input(f.name, (v) => mutate(() => (f.name = v.trim() || `Floor ${i}`))),
          i
            ? removeButton(() =>
                showConfirmModal("Delete Floor?", [el("p", {}, `Delete ${f.name} and its teleporters and blocks?`)], {
                  onOkay: () => {
                    floorIndex = 0;
                    selected = null;
                    mutate(() => {
                      const e = edit();
                      e.floors.splice(i, 1);
                      const shift = (s: Spot) => ({ ...s, floor: s.floor > i ? s.floor - 1 : s.floor });
                      e.teleporters = e.teleporters
                        .filter((t) => t.a.floor !== i && t.b.floor !== i)
                        .map((t) => ({ a: shift(t.a), b: shift(t.b) }));
                      e.blocks = e.blocks.filter((b) => b.floor !== i).map(shift);
                    });
                    persist();
                  },
                }),
              )
            : null,
        ),
      ),
      feButton("+ Floor", { onClick: addFloor }),
      note(
        session().chapter
          ? `Used by ${session().chapter!.id}: units, waves and triggers are saved in that chapter.`
          : "No chapter uses this map yet: units and triggers are saved in the map file.",
      ),
    ];
  };

  const renderInspector = () => {
    inspectorTabs.replaceChildren(
      ...(["Selection", "Units", "Waves", "Triggers", "Meta"] as const).map((name) =>
        tab(name === "Selection" ? "Select" : name, inspector === name, () => {
          inspector = name;
          renderInspector();
        }),
      ),
    );
    const panels = { Selection: selectionPanel, Units: unitsPanel, Waves: wavesPanel, Triggers: triggersPanel, Meta: metaPanel };
    inspectorBody.replaceChildren(...(panels[inspector]().filter(Boolean) as Array<Node | string>));
  };

  const renderAll = () => {
    if (!root.isConnected) return;
    renderMapBar();
    if (!data.map) return;
    floorIndex = Math.min(Math.max(0, floorIndex), edit().floors.length - 1);
    renderToolbar();
    renderPalette();
    renderInspector();
    draw();
  };

  // ----- Load Map modal -----
  const show = async (id: string) => {
    await openMap(data, id);
    floorIndex = 0;
    selected = null;
    selectedTrigger = -1;
    pendingPad = null;
    viewport.scrollTo(0, 0);
    persist();
    layout();
  };

  let folderSaves: Promise<unknown> = Promise.resolve();

  function openLoadModal(): void {
    let showVanilla = false;
    const projectMapIds = new Set(
      data.catalog.maps
        .filter((m) => (m as { source?: string }).source !== "base")
        .map((m) => m.id),
    );
    const allMapIds = new Set(data.catalog.maps.map((m) => m.id));
    let picked: AssetTreeNode | null = null;
    const treeHost = el("div", {});

    const buildNodes = (): AssetTreeNode[] => {
      const allowed = showVanilla ? allMapIds : projectMapIds;
      const stored = data.folders.filter((n) => n.kind === "folder" || allowed.has(n.id));
      const missing = [...allowed].filter((id) => !stored.some((n) => n.id === id));
      const nodes: AssetTreeNode[] = [
        ...stored.map((n) => ({ ...n })),
        ...missing.map((id): AssetTreeNode => ({ id, name: id, kind: "asset", parentId: null })),
      ];
      for (const node of nodes) node.badge = data.chapters.find((c) => c.map === node.id)?.id.toUpperCase();
      return nodes;
    };

    const initialNodes = buildNodes();
    const names = new Map(initialNodes.map((n) => [n.id, n.name]));
    picked = initialNodes.find((n) => n.id === data.map?.id) ?? null;

    const saveTree = (next: AssetTreeNode[]) => {
      data.folders = next.map(({ id, name, kind, parentId }) => ({ id, name, kind, parentId }));
      const folders = data.folders;
      const renamed = next.filter((n) => n.kind === "asset" && (names.get(n.id) ?? "New Map") !== n.name);
      for (const n of next) names.set(n.id, n.name);
      folderSaves = folderSaves
        .then(async () => {
          await api.putFolders(data.slug, { maps: folders });
          for (const node of renamed) {
            const doc = await api.getDocument<MapDoc>(data.slug, "maps", node.id);
            await api.putDocument(data.slug, "maps", node.id, { ...doc, name: node.name });
            const open = data.map;
            if (open?.id === node.id) {
              const clean = !isDirty(open);
              open.doc.name = open.edit.name = node.name;
              if (clean) open.saved = snapshot(open.edit);
              renderAll();
            }
          }
        })
        .catch(fail);
    };

    const load = (node: AssetTreeNode) => {
      const go = () => void folderSaves.then(() => show(node.id)).catch(fail);
      if (node.id === data.map?.id) return;
      if (!isDirty(data.map)) return go();
      showConfirmModal("Discard Unsaved Changes?", [el("p", {}, `${data.map!.edit.name} has unsaved edits.`)], { onOkay: go });
    };

    let closeModal: () => void = () => undefined;
    const renderTree = () => {
      const nodes = buildNodes();
      const tree = feAssetTree({
        nodes,
        selectedId: picked?.id ?? null,
        assetLabel: "maps",
        onSelect: (node) => (picked = node?.kind === "asset" ? node : null),
        onDoubleClickAsset: (node) => {
          closeModal();
          load(node);
        },
        onChange: saveTree,
      });
      treeHost.replaceChildren(tree);
    };
    renderTree();

    const vanillaCheck = el("input", { type: "checkbox" });
    vanillaCheck.addEventListener("change", () => {
      showVanilla = vanillaCheck.checked;
      renderTree();
    });

    closeModal = showConfirmModal(
      "Load Map",
      [
        el("label", { class: "fe-check-row", style: "margin-bottom: 8px;" }, vanillaCheck, "Show Vanilla FE8 Maps"),
        treeHost,
      ],
      {
        onOkay: () => picked && load(picked),
      },
    );
  }

  // ----- Mount -----
  const save = async () => {
    try {
      await saveMap(data);
    } catch (error) {
      fail(error);
    }
    renderAll();
  };

  const layout = () => {
    if (!data.map) {
      root.replaceChildren(
        el("div", { class: "fe-mapeditor-empty" }, feWindow("Map Editor", [mapBar, note("This project has no maps yet. Click New Map or Load Map...")])),
      );
      renderMapBar();
      return;
    }
    root.replaceChildren(
      el("div", { class: "fe-mapeditor-bar" }, mapBar),
      el(
        "div",
        { class: "mockup-3pane fe-mapeditor" },
        feWindow("Palette", [palette]),
        el("div", { class: "fe-mapeditor-main" }, floorTabs, toolbar, viewport, status),
        feWindow("Inspector", [inspectorTabs, inspectorBody]),
      ),
    );
    renderAll();
  };

  activeSave = () => (root.isConnected ? save() : null);
  keyHandler = (e) => {
    if (!root.isConnected || document.querySelector(".fe-modal-backdrop")) return;
    const key = e.key.toLowerCase();
    const target = e.target as HTMLElement | null;
    const typing = !!target && (target.matches?.("input, textarea, select") || target.isContentEditable);
    if (e.ctrlKey || e.metaKey) {
      if (key === "s") void save();
      else if (!typing && key === "z") void travel(e.shiftKey ? "redo" : "undo").catch(fail);
      else if (!typing && key === "y") void travel("redo").catch(fail);
      else return;
      e.preventDefault();
      return;
    }
    if (typing || e.altKey) return;
    if (key === "tab") {
      e.preventDefault();
      if (!showUnitNames) {
        showUnitNames = true;
        draw();
      }
      return;
    }
    if (key === "g") {
      showGrid = !showGrid;
      renderToolbar();
      draw();
      e.preventDefault();
      return;
    }
    if (key === "t") {
      showTerrain = !showTerrain;
      renderToolbar();
      draw();
      e.preventDefault();
      return;
    }
    const matched = TOOLS.find((t) => t.shortcut === key);
    if (!matched) return;
    tool = matched.id;
    pendingPad = null;
    preview = null;
    if (matched.id === "unit") inspector = "Units";
    if (matched.id === "trigger") inspector = "Triggers";
    persist();
    renderAll();
    e.preventDefault();
  };
  keyUpHandler = (e) => {
    if (e.key.toLowerCase() === "tab" && showUnitNames) {
      showUnitNames = false;
      draw();
    }
  };
  blurHandler = () => {
    if (showUnitNames) {
      showUnitNames = false;
      draw();
    }
  };

  if (root.isConnected) {
    layout();
    viewport.scrollTo(workspace?.pan.x ?? 0, workspace?.pan.y ?? 0);
  }
}
