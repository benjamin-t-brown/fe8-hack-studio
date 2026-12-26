import type { Brush } from "./autotile";

/** Typed client for the local Hack Studio API (server/app.py, proxied at /api by Vite). */

export interface Project {
  slug: string;
  name: string;
  template: "vanilla" | "starter";
  created: string;
  updated: string;
  chapters: number;
  maps: number;
}

export interface WorkspaceState {
  activeApp: string;
  chapter: string | null;
  map: string | null;
  floor: number;
  zoom: number;
  pan: { x: number; y: number };
  tool: string;
}

export interface Catalog {
  items: Array<{ id: number; name?: string }>;
  characters: Array<{ id: number; name: string; portraitId: number }>;
  classes: Array<{ id: number; name: string; spriteId: number }>;
  portraits: Array<{ id: number }>;
  sprites: Array<{ id: number }>;
  tilesets: Array<TilesetInfo>;
  units: Array<{ key: string; class: number; portrait?: number }>;
  maps: Array<{ id: string }>;
  chapters: Array<{ id: string }>;
}

export interface TilesetIds {
  obj1: number;
  obj2: number;
  palette: number;
  config: number;
}

export interface TilesetInfo extends TilesetIds {
  id: number;
  /** Vanilla FE8 chapter slots that use this tileset. */
  chapters: number[];
}

export interface FolderNode {
  id: string;
  name: string;
  kind: "folder" | "asset";
  parentId: string | null;
}

export interface UnitTemplate {
  character: number;
  class: number;
  level: number;
  items?: string[];
  portrait?: number;
  ai?: number[];
}

export interface UnitsFile {
  format: 1;
  units: Record<string, UnitTemplate>;
}

export interface ItemsFile {
  format: 1;
  items: Record<string, { id: number }>;
}

export interface CampaignChapter {
  id: string;
  kind: "playable" | "cutscene";
  title: string;
  objective: string;
  goal: string;
  map: string | null;
  bgm: number;
  fog: boolean;
  prepScreen: boolean;
  saveScreen: boolean;
  victory: string;
  /** Null follows the campaign order; "end" finishes the campaign. */
  next: string | null;
  branches: Array<{ flag: string; next: string }>;
  opening: Array<Record<string, unknown>>;
}

export interface Campaign {
  name: string;
  chapters: CampaignChapter[];
}

export interface ItemFields {
  name: string;
  description: string;
  weaponType: number;
  might: number;
  hit: number;
  crit: number;
  weight: number;
  uses: number;
  minRange: number;
  maxRange: number;
  rank: number;
  price: number;
  wexp: number;
  /** Vanilla item whose 16x16 icon this item shows. */
  iconSource: number;
  counter: boolean;
  rankless: boolean;
  aoe: string;
  element: string;
  split: number;
  saphryn: string;
}

export interface ItemDoc extends ItemFields {
  id: number;
  key: string | null;
  status: "vanilla" | "edited" | "new";
}

export interface ItemCatalog {
  items: ItemDoc[];
  freeSlots: number;
  nextId: number | null;
}

export interface TerrainStats {
  name: string;
  def: number;
  avo: number;
  res: number;
  /** Movement cost per group id; -1 is impassable. */
  costs: Record<string, number>;
}

export interface TerrainOverride extends Partial<TerrainStats> {
  /** New terrains: vanilla terrain whose battle background they borrow. */
  base?: number;
}

export interface TerrainsData {
  terrains: Record<string, TerrainOverride>;
  vanilla: Array<TerrainStats & { id: number; label: string }>;
  groups: Array<{ id: string; label: string }>;
  firstNewId: number;
  maxId: number;
}

export interface TilesetConfig {
  tileset: number;
  /** Other tilesets that share this one's terrain table. */
  shared: number[];
  /** Metatile index -> terrain id, only where it differs from vanilla. */
  terrain: Record<string, number>;
  brushes: Brush[];
}

export interface ScriptList {
  /** `chapter` is the chapter a script file belongs to; null for helper files. */
  scripts: Array<{ name: string; chapter: string | null }>;
  chapters: Array<{ id: string; script: string }>;
}

export interface ScriptDiagnostic {
  line: number;
  col: number;
  endCol: number;
  severity: "error" | "warning";
  message: string;
}

export interface StageLine {
  line: number;
  speaker: string;
  emote: string;
  portrait: number | null;
  pages: string[];
  options?: string[];
}

export interface LintResult {
  diagnostics: ScriptDiagnostic[];
  stage: StageLine[];
  scripts: Array<{
    name: string;
    trigger: string | null;
    line: number;
    code: Array<{ offset: number; text: string; words: string[] }>;
  }>;
}

export interface ScriptCatalog {
  commands: Array<{ name: string; params: string[]; doc: string }>;
  conditionals: Array<{ name: string; doc: string }>;
  triggers: string[];
  emotes: string[];
  units: Array<{ name: string; portrait: number | null; project: boolean }>;
  portraits: number[];
  waves: string[];
  flags: string[];
  globalFlags: string[];
  chapters: string[];
  helpers: string[];
}

export interface BuildResult {
  chapters: string[];
  elapsedMs: number;
  romUrl: string;
  romSha1: string;
  quickBoot: { chapter: string; rom_chapter: number } | null;
  warnings: string[];
}

export interface NativeLaunch {
  launched: boolean;
  command: string[];
  build: BuildResult;
}

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const response = await fetch(`/api${path}`, {
    method,
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await response.json().catch(() => null);
  if (!response.ok || data === null) {
    throw new ApiError(data?.error ?? `API unavailable (HTTP ${response.status})`, response.status);
  }
  return data as T;
}

const project = (slug: string) => `/projects/${encodeURIComponent(slug)}`;

export const api = {
  listProjects: () => request<Project[]>("GET", "/projects"),
  createProject: (name: string, template: Project["template"]) =>
    request<Project>("POST", "/projects", { name, template }),
  duplicateProject: (slug: string) => request<Project>("POST", `${project(slug)}/duplicate`, {}),
  deleteProject: (slug: string) => request<{ deleted: string }>("DELETE", project(slug)),
  getProject: (slug: string) => request<Project>("GET", project(slug)),
  getState: (slug: string) => request<WorkspaceState>("GET", `${project(slug)}/state`),
  putState: (slug: string, state: WorkspaceState) => request<WorkspaceState>("PUT", `${project(slug)}/state`, state),
  listScripts: (slug: string) => request<ScriptList>("GET", `${project(slug)}/scripts`),
  getScript: (slug: string, name: string) =>
    request<{ name: string; source: string }>("GET", `${project(slug)}/scripts/${encodeURIComponent(name)}`),
  putScript: (slug: string, name: string, source: string) =>
    request<unknown>("PUT", `${project(slug)}/scripts/${encodeURIComponent(name)}`, { source }),
  deleteScript: (slug: string, name: string) =>
    request<unknown>("DELETE", `${project(slug)}/scripts/${encodeURIComponent(name)}`),
  lintScript: (slug: string, name: string, source: string) =>
    request<LintResult>("POST", `${project(slug)}/scripts/lint`, { name, source }),
  scriptCatalog: (slug: string, name: string | null) =>
    request<ScriptCatalog>("GET", `${project(slug)}/scripts/catalog${name ? `?name=${encodeURIComponent(name)}` : ""}`),
  getCatalog: (slug: string) => request<Catalog>("GET", `${project(slug)}/catalog`),
  getFolders: (slug: string) => request<Record<string, FolderNode[]>>("GET", `${project(slug)}/folders`),
  putFolders: (slug: string, folders: Record<string, FolderNode[]>) =>
    request<unknown>("PUT", `${project(slug)}/folders`, folders),
  getDocument: <T>(slug: string, group: "maps" | "chapters", id: string) =>
    request<T>("GET", `${project(slug)}/${group}/${encodeURIComponent(id)}`),
  putDocument: (slug: string, group: "maps" | "chapters", id: string, data: object) =>
    request<unknown>("PUT", `${project(slug)}/${group}/${encodeURIComponent(id)}`, data),
  getUnits: (slug: string) => request<UnitsFile>("GET", `${project(slug)}/units`),
  putUnits: (slug: string, data: UnitsFile) => request<UnitsFile>("PUT", `${project(slug)}/units`, data),
  getItems: (slug: string) => request<ItemsFile>("GET", `${project(slug)}/items`),
  putItems: (slug: string, data: ItemsFile) => request<ItemsFile>("PUT", `${project(slug)}/items`, data),
  getCampaign: (slug: string) => request<Campaign>("GET", `${project(slug)}/campaign`),
  putCampaign: (slug: string, chapters: CampaignChapter[]) =>
    request<Campaign>("PUT", `${project(slug)}/campaign`, { chapters }),
  getItemCatalog: (slug: string) => request<ItemCatalog>("GET", `${project(slug)}/item-catalog`),
  createItem: (slug: string, fields: Partial<ItemFields> & { template: number }) =>
    request<ItemDoc>("POST", `${project(slug)}/items`, fields),
  putItem: (slug: string, id: number, fields: Partial<ItemFields>) =>
    request<ItemDoc>("PUT", `${project(slug)}/items/${id}`, fields),
  deleteItem: (slug: string, id: number) => request<unknown>("DELETE", `${project(slug)}/items/${id}`),
  build: (slug: string, chapter?: string | null) =>
    request<BuildResult>("POST", `${project(slug)}/build${chapter ? `?chapter=${encodeURIComponent(chapter)}` : ""}`, {}),
  launchNative: (slug: string, chapter?: string | null) =>
    request<NativeLaunch>("POST", `${project(slug)}/launch-native`, chapter ? { chapter } : {}),
  getProjectTilesets: (slug: string) =>
    request<Array<TilesetInfo & { terrain: number[] }>>("GET", `${project(slug)}/tilesets`),
  getBrushes: (slug: string, tileset: number) => request<Brush[]>("GET", `${project(slug)}/tilesets/${tileset}/brushes`),
  getTerrainNames: (slug: string) => request<string[]>("GET", `${project(slug)}/terrain-names`),
  getTerrains: (slug: string) => request<TerrainsData>("GET", `${project(slug)}/terrains`),
  putTerrains: (slug: string, terrains: TerrainsData["terrains"]) =>
    request<TerrainsData>("PUT", `${project(slug)}/terrains`, { terrains }),
  getTilesetConfig: (slug: string, tileset: number) =>
    request<TilesetConfig>("GET", `${project(slug)}/tileset-configs/${tileset}`),
  putTilesetConfig: (slug: string, tileset: number, config: Pick<TilesetConfig, "terrain" | "brushes">) =>
    request<TilesetConfig>("PUT", `${project(slug)}/tileset-configs/${tileset}`, config),
};

export const assetUrl = {
  tileset: (id: number) => `/api/tilesets/${id}.png`,
  mapSprite: (id: number, faction: "player" | "enemy" | "npc") => `/api/sprites/map/${id}.png?faction=${faction}`,
  portrait: (id: number) => `/api/portraits/${id}.png`,
  itemIcon: (id: number) => `/api/icons/item/${id}.png`,
  affinityIcon: (id: number) => `/api/icons/affinity/${id}.png`,
};
