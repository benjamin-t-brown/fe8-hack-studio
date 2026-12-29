import type { Brush } from "./autotile";

/** Typed client for the local Hack Studio API (server/app.py, proxied at /api by Vite). */

export interface Project {
  slug: string;
  name: string;
  author?: string;
  version?: string;
  description?: string;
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
  items: Array<{ id: number; name?: string; uses?: number }>;
  characters: Array<{ id: number; name: string; portraitId: number }>;
  classes: Array<{ id: number; name: string; spriteId: number; footprint?: [number, number] }>;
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
  /** Set on project tilesets cloned from a vanilla one: any chapter may use them. */
  custom?: boolean;
  name?: string;
  sourceTilesetId?: number;
}

export type TilesetSheet = "obj1" | "obj2";

/** A tileset's Aseprite sheets; `files[sheet]` is null until exported. */
export interface TilesetGraphics {
  id: number;
  custom: boolean;
  name: string;
  sourceTilesetId: number;
  previewBank: number;
  files: Partial<Record<TilesetSheet, string | null>>;
  /** Other vanilla tilesets drawn with the same sheet. */
  shared: Partial<Record<TilesetSheet, number[]>>;
  error: string | null;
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
  faction?: "player" | "enemy" | "npc";
  drop?: boolean;
  items?: string[];
  /** Optional per-slot starting uses (slot index "0".."3" -> uses). */
  itemUses?: Record<string, number>;
  portrait?: number;
  ai?: number[];
  /** [width, height] in tiles (1..3) for a multi-tile unit; defaults to the class's. */
  footprint?: [number, number];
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
  previousId?: string;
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
  openingScript?: string | null;
  rpgscript?: string | null;
  opening: Array<Record<string, unknown>>;
}

export interface Campaign {
  name: string;
  chapters: CampaignChapter[];
  features?: Record<string, boolean>;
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

export interface TilesetPalette {
  tileset: number;
  paletteAsset: number;
  shared: number[];
  vanilla: string[];
  colors: string[];
  edited: boolean;
}

export interface ScriptList {
  /** `chapter` is the chapter a script file belongs to; null for helper files. */
  scripts: Array<{ name: string; chapter: string | null }>;
  chapters: Array<{ id: string; script: string; title?: string }>;
  functions?: Array<{ name: string; file: string; trigger: string | null }>;
}

export interface ScriptDiagnostic {
  line: number;
  col: number;
  endCol: number;
  severity: "error" | "warning" | "info";
  message: string;
}

export interface StagePortrait {
  slot: string;
  speaker: string;
  portrait: number | null;
}

export interface StageEvent {
  kind:
    | "showPortrait"
    | "movePortrait"
    | "removePortrait"
    | "clearPortraits"
    | "fadeIn"
    | "fadeOut"
    | "setBackground"
    | "clearBackground"
    | "wait"
    | "loadUnits"
    | "moveUnit"
    | "camera";
  unit?: string;
  slot?: string | null;
  target?: string;
  speed?: number;
  bg?: number;
  ms?: number;
  wave?: string;
  x?: number;
  y?: number;
  inline?: boolean;
  immediate?: boolean;
}

export interface StageLine {
  line: number;
  speaker: string | null;
  emote: string;
  portrait: number | null;
  pages: string[];
  options?: string[];
  cast?: StagePortrait[];
  action?: string;
  event?: StageEvent;
}

export interface LintResult {
  diagnostics: ScriptDiagnostic[];
  stage: StageLine[];
  scripts: Array<{
    name: string;
    trigger: string | null;
    line: number;
    stage?: StageLine[];
    code: Array<{ offset: number; text: string; words: string[] }>;
  }>;
}

export interface ScriptCatalog {
  commands: Array<{ name: string; params: string[]; doc: string }>;
  conditionals: Array<{ name: string; doc: string }>;
  triggers: string[];
  emotes: string[];
  portraitSlots: string[];
  backgrounds?: Array<{ id: number; key: string; name: string }>;
  units: Array<{ name: string; portrait: number | null; project: boolean }>;
  portraits: number[];
  waves: string[];
  flags: string[];
  globalFlags: string[];
  chapters: string[];
  markers?: Array<{ name: string; x: number; y: number }>;
  items?: string[];
  helpers: string[];
}

export interface CharacterBaseStats {
  hp: number;
  pow: number;
  skl: number;
  spd: number;
  def: number;
  res: number;
  lck: number;
  con: number;
}

export interface CharacterGrowths {
  hp: number;
  pow: number;
  skl: number;
  spd: number;
  def: number;
  res: number;
  lck: number;
}

export interface CharacterFields {
  name: string;
  description: string;
  defaultClass: number;
  portraitId: number;
  affinity: number;
  baseLevel: number;
  baseStats: CharacterBaseStats;
  growths: CharacterGrowths;
  weaponRanks: number[];
  attributes: number;
}

export interface CharacterDoc extends CharacterFields {
  id: number;
  status: "vanilla" | "edited" | "new";
}

export interface CharacterCatalog {
  characters: CharacterDoc[];
  nextId: number | null;
  freePlayerSlots: number;
}

export interface ClassBattleAnim {
  weaponType: number;
  isWeaponType: boolean;
  animId: number;
  animName: string;
}

export interface ClassFields {
  name: string;
  description: string;
  promotion: number;
  spriteId: number;
  slowWalking: number;
  defaultPortrait: number;
  baseStats: { hp: number; pow: number; skl: number; spd: number; def: number; res: number; con: number; mov: number };
  maxStats: { hp: number; pow: number; skl: number; spd: number; def: number; res: number; con: number };
  growths: { hp: number; pow: number; skl: number; spd: number; def: number; res: number; lck: number };
  promoGains: { hp: number; pow: number; skl: number; spd: number; def: number; res: number };
  attributes: number;
  weaponRanks: number[];
  /** [width, height] in map tiles, 1..3 each. */
  footprint: [number, number];
}

export interface ClassDoc extends ClassFields {
  id: number;
  battleAnims: ClassBattleAnim[];
  status: "vanilla" | "edited";
}

export interface ClassCatalog {
  classes: ClassDoc[];
}

export interface BattleAnimFrames {
  width: number;
  height: number;
  images: string[];
  frames: Array<{ duration: number; image: number }>;
  hitFrame: number | null;
  custom?: boolean;
}

export interface BattleAnimModeTiming {
  frames: Array<{ frame: number; duration: number }>;
  strikeFrame: number | null;
}

export interface BattleAnimDoc {
  id: number;
  name: string;
  sourceAnimId: number;
  file: string;
  path: string;
  /** Mode name -> per-mode PNG; empty for older animations with a single sheet.png. */
  sheets: Record<string, string>;
  modes: Record<string, BattleAnimModeTiming>;
}

export interface EffectStep {
  frame: number;
  duration: number;
}

export interface EffectDoc {
  id: string;
  name: string;
  template: string | null;
  /** The vanilla effect this one replaces in game; null for an unused draft. */
  target: string | null;
  file: string;
  path: string;
  frameCount: number;
  hitFrame: number | null;
  hitDelay?: number;
  blend?: { mode: "alpha" | "additive" | "opaque"; eva?: number; evb?: number };
  sfx?: Record<string, number | null>;
  sequences: Record<string, EffectStep[]>;
  variants: string[];
  /** Why the files on disk would not build. */
  error: string | null;
}

export interface EffectList {
  effects: EffectDoc[];
  templates: Array<{ id: string; name: string; kind: "map" | "battle" }>;
}

export interface EffectFrames {
  width: number;
  height: number;
  images: string[];
  frames: Array<{ duration: number; image: number }>;
  /** null for templates without an impact step. */
  hitFrame: number | null;
}

export interface PortraitAsset {
  id: number;
  name: string;
  status: "vanilla" | "edited" | "new";
  hasMini: boolean;
}

export interface SpriteAsset {
  id: number;
  name: string;
  size: number;
  status: "vanilla" | "edited" | "new";
  /** Classes that use this map sprite (project class edits applied). */
  classIds: number[];
  hasMoving: boolean;
  movingEdited: boolean;
}

export interface ProjectAssets {
  portraits: PortraitAsset[];
  sprites: SpriteAsset[];
  nextPortraitId: number | null;
  nextSpriteId: number | null;
}

export interface IconAsset {
  id: number;
  name: string;
  status: "vanilla" | "edited" | "new";
}

export interface IconList {
  icons: IconAsset[];
  nextIconId: number | null;
}

export type IconFile = IconAsset & { file: string; path: string };

export interface BuildResult {
  chapters: string[];
  elapsedMs: number;
  romUrl: string;
  romSha1: string;
  quickBoot: { chapter: string; rom_chapter: number } | null;
  warnings: string[];
  errors?: string[];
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

export interface TileAnimTarget {
  objAnimId?: number;
  tileset?: number;
  chapter?: number;
}

/** A project animation of the map tiles (projects/<slug>/tile_anims/<id>/). */
export interface TileAnimDoc {
  id: string;
  name: string;
  file: string;
  path: string;
  error: string | null;
  /** Vanilla objAnimId it was made from. */
  source: number | null;
  tileset: number | null;
  /** Null: a draft that is not used in game. */
  target: TileAnimTarget | null;
  tilesPerFrame: number;
  paletteBank: number;
  /** Durations in 60fps ticks. */
  frames: Array<{ duration: number }>;
}

export interface TileAnimList {
  anims: TileAnimDoc[];
  vanilla: Array<{ objAnimId: number; tilesPerFrame: number; frames: Array<{ duration: number }> }>;
  tilesets: Array<{ tileset: number; objAnimIds: Array<{ objAnimId: number; chapters: number[] }> }>;
}

export interface TileAnimFrames {
  paletteBank: number;
  tilesPerFrame: number;
  frames: Array<{ duration: number; image: string }>;
}

/** The animated metatiles of a map: each image is laid out like the tileset sheet. */
export interface TileAnimPreview {
  objAnimId: number;
  source: string | null;
  error: string | null;
  metatiles: number[];
  frames: Array<{ duration: number; image: string }>;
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
  getSettings: () =>
    request<{
      spriteEditor: string;
      asepriteExe: string;
      paintDotNetExe: string;
      detectedEditor: string;
      detectedAseprite: string;
      detectedPaintDotNet: string;
    }>("GET", "/settings"),
  putSettings: (body: { spriteEditor?: string; asepriteExe?: string; paintDotNetExe?: string }) =>
    request<{
      spriteEditor: string;
      asepriteExe: string;
      paintDotNetExe: string;
      detectedEditor: string;
      detectedAseprite: string;
      detectedPaintDotNet: string;
    }>("PUT", "/settings", body),
  listProjects: () => request<Project[]>("GET", "/projects"),
  createProject: (name: string, template: Project["template"]) =>
    request<Project>("POST", "/projects", { name, template }),
  duplicateProject: (slug: string) => request<Project>("POST", `${project(slug)}/duplicate`, {}),
  deleteProject: (slug: string) => request<{ deleted: string }>("DELETE", project(slug)),
  getProject: (slug: string) => request<Project>("GET", project(slug)),
  updateProject: (slug: string, patch: { name?: string; author?: string; version?: string; description?: string }) =>
    request<Project>("PUT", project(slug), patch),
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
  getAssets: (slug: string) => request<ProjectAssets>("GET", `${project(slug)}/assets`),
  importPortrait: (
    slug: string,
    body: { name: string; id?: number; pngBase64: string; registerSpeaker?: boolean },
  ) => request<PortraitAsset & { speaker?: string | null }>("POST", `${project(slug)}/portraits`, body),
  deletePortrait: (slug: string, id: number) => request<{ deleted: number }>("DELETE", `${project(slug)}/portraits/${id}`),
  exportPortrait: (slug: string, id: number) =>
    request<{ id: number; file: string; mini: string | null; palette: string; path: string }>(
      "POST",
      `${project(slug)}/portraits/${id}/export`,
      {},
    ),
  clonePortrait: (slug: string, id: number) =>
    request<PortraitAsset & { file: string; mini: string }>("POST", `${project(slug)}/portraits/${id}/clone`, {}),
  importPortraitMini: (slug: string, id: number, pngBase64: string) =>
    request<{ id: number; file: string }>("POST", `${project(slug)}/portraits/${id}/mini`, { pngBase64 }),
  cloneSprite: (slug: string, id: number, classId?: number) =>
    request<{ id: number; name: string; file: string; moving: string | null }>(
      "POST",
      `${project(slug)}/sprites/${id}/clone`,
      { classId },
    ),
  exportSpriteMoving: (slug: string, id: number, classId?: number) =>
    request<{ id: number; classId: number | null; file: string; path: string }>(
      "POST",
      `${project(slug)}/sprites/${id}/moving/export`,
      { classId },
    ),
  importSpriteMoving: (slug: string, id: number, pngBase64: string, classId?: number) =>
    request<{ id: number; classId: number | null; file: string }>("POST", `${project(slug)}/sprites/${id}/moving`, {
      pngBase64,
      classId,
    }),
  installAsepritePalettes: () =>
    request<{ path: string; files: string[] }>("POST", "/settings/install-aseprite-palettes", {}),
  installPaintDotNetPalettes: () =>
    request<{ path: string; files: string[] }>("POST", "/settings/install-paintdotnet-palettes", {}),
  importSprite: (
    slug: string,
    // Without pngBase64 a giant size (3 = 48×48, 4 = 64×64) starts from a placeholder sheet.
    body: { name: string; id?: number; size?: number; pngBase64?: string },
  ) => request<SpriteAsset>("POST", `${project(slug)}/sprites`, body),
  deleteSprite: (slug: string, id: number) => request<{ deleted: number }>("DELETE", `${project(slug)}/sprites/${id}`),
  exportStandingSprite: (slug: string, id: number) =>
    request<{ id: number; file: string; path: string }>("POST", `${project(slug)}/sprites/${id}/export`, {}),
  exportMovingSprite: (slug: string, classId: number) =>
    request<{ classId: number; file: string; path: string }>("POST", `${project(slug)}/moving-sprites/${classId}/export`, {}),
  openAssetInAseprite: (slug: string, file: string, editor?: "aseprite" | "paintdotnet") =>
    request<{ opened: boolean; editor: string; path: string; palette?: string }>(
      "POST",
      `${project(slug)}/assets/open`,
      editor ? { file, editor } : { file },
    ),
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
  putCampaign: (slug: string, chapters: CampaignChapter[], features?: Record<string, boolean>) =>
    request<Campaign>("PUT", `${project(slug)}/campaign`, features ? { chapters, features } : { chapters }),
  getItemCatalog: (slug: string) => request<ItemCatalog>("GET", `${project(slug)}/item-catalog`),
  createItem: (slug: string, fields: Partial<ItemFields> & { template: number }) =>
    request<ItemDoc>("POST", `${project(slug)}/items`, fields),
  putItem: (slug: string, id: number, fields: Partial<ItemFields>) =>
    request<ItemDoc>("PUT", `${project(slug)}/items/${id}`, fields),
  deleteItem: (slug: string, id: number) => request<unknown>("DELETE", `${project(slug)}/items/${id}`),
  getCharacterCatalog: (slug: string) => request<CharacterCatalog>("GET", `${project(slug)}/character-catalog`),
  createCharacter: (slug: string, body: Partial<CharacterFields> & { id?: number }) =>
    request<CharacterDoc>("POST", `${project(slug)}/characters`, body),
  putCharacter: (slug: string, id: number, patch: Partial<CharacterFields>) =>
    request<CharacterDoc>("PUT", `${project(slug)}/characters/${id}`, patch),
  deleteCharacter: (slug: string, id: number) => request<CharacterDoc>("DELETE", `${project(slug)}/characters/${id}`),
  getClassCatalog: (slug: string) => request<ClassCatalog>("GET", `${project(slug)}/class-catalog`),
  putClass: (slug: string, id: number, patch: Partial<ClassFields> & { battleAnims?: Record<string, number> }) =>
    request<ClassDoc>("PUT", `${project(slug)}/classes/${id}`, patch),
  deleteClass: (slug: string, id: number) => request<ClassDoc>("DELETE", `${project(slug)}/classes/${id}`),
  getBattleAnimFrames: (slug: string, animId: number, faction: "player" | "enemy" | "npc", mode: number) =>
    request<BattleAnimFrames>("GET", `${project(slug)}/battle-anims/${animId}/frames?faction=${faction}&mode=${mode}`),
  listBattleAnims: (slug: string) => request<{ anims: BattleAnimDoc[] }>("GET", `${project(slug)}/battle-anims`),
  exportBattleAnim: (slug: string, animId: number, mode?: string) =>
    request<BattleAnimDoc>("POST", `${project(slug)}/battle-anims/${animId}/export`, { mode }),
  newBattleAnim: (slug: string, sourceAnimId: number) =>
    request<BattleAnimDoc>("POST", `${project(slug)}/battle-anims`, { sourceAnimId }),
  putBattleAnim: (
    slug: string,
    animId: number,
    body: { mode: string; frames?: Array<{ frame: number; duration: number }>; strikeFrame?: number },
  ) => request<BattleAnimDoc>("PUT", `${project(slug)}/battle-anims/${animId}`, body),
  deleteBattleAnim: (slug: string, animId: number) =>
    request<{ deleted: number }>("DELETE", `${project(slug)}/battle-anims/${animId}`),
  listIcons: (slug: string) => request<IconList>("GET", `${project(slug)}/icons`),
  exportIcon: (slug: string, id: number) => request<IconFile>("POST", `${project(slug)}/icons/${id}/export`, {}),
  cloneIcon: (slug: string, id: number) => request<IconFile>("POST", `${project(slug)}/icons/${id}/clone`, {}),
  importIcon: (slug: string, body: { pngBase64: string; id?: number; name?: string }) =>
    request<IconFile>("POST", `${project(slug)}/icons`, body),
  deleteIcon: (slug: string, id: number) => request<{ deleted: number }>("DELETE", `${project(slug)}/icons/${id}`),
  listEffects: (slug: string) => request<EffectList>("GET", `${project(slug)}/effects`),
  exportEffect: (slug: string, id: string, overwrite = false) =>
    request<EffectDoc>("POST", `${project(slug)}/effects/${id}/export`, { overwrite }),
  newEffect: (slug: string, body: { id: string; template: string; name?: string }) =>
    request<EffectDoc>("POST", `${project(slug)}/effects`, body),
  putEffect: (
    slug: string,
    id: string,
    body: Partial<Pick<EffectDoc, "target" | "hitFrame" | "hitDelay" | "blend" | "sfx" | "sequences">>,
  ) => request<EffectDoc>("PUT", `${project(slug)}/effects/${id}`, body),
  deleteEffect: (slug: string, id: string) =>
    request<{ deleted: string }>("DELETE", `${project(slug)}/effects/${id}`),
  getEffectFrames: (slug: string, id: string, sequence: string, variant: string) =>
    request<EffectFrames>("GET", `${project(slug)}/effects/${id}/frames?sequence=${sequence}&variant=${variant}`),
  build: (slug: string, chapter?: string | null, playtest = false) => {
    const params = new URLSearchParams();
    if (chapter) params.set("chapter", chapter);
    if (playtest) params.set("playtest", "1");
    const qs = params.toString();
    return request<BuildResult>("POST", `${project(slug)}/build${qs ? `?${qs}` : ""}`, {});
  },
  launchNative: (slug: string, chapter?: string | null) =>
    request<NativeLaunch>("POST", `${project(slug)}/launch-native`, chapter ? { chapter } : {}),
  listTileAnims: (slug: string) => request<TileAnimList>("GET", `${project(slug)}/tile-anims`),
  exportTileAnim: (slug: string, objAnimId: number, tileset: number, overwrite = false) =>
    request<TileAnimDoc>("POST", `${project(slug)}/tile-anims/export`, { objAnimId, tileset, overwrite }),
  newTileAnim: (slug: string, body: { id: string; tileset: number; source?: number; clone?: string; name?: string }) =>
    request<TileAnimDoc>("POST", `${project(slug)}/tile-anims`, body),
  putTileAnim: (
    slug: string,
    id: string,
    body: {
      name?: string;
      target?: TileAnimTarget | null;
      paletteBank?: number;
      frames?: Array<{ duration: number; from?: number }>;
    },
  ) => request<TileAnimDoc>("PUT", `${project(slug)}/tile-anims/${id}`, body),
  deleteTileAnim: (slug: string, id: string) => request<{ deleted: string }>("DELETE", `${project(slug)}/tile-anims/${id}`),
  getTileAnimFrames: (slug: string, query: { tileset: number; id?: string; objAnimId?: number; bank?: number }) =>
    request<TileAnimFrames>(
      "GET",
      `${project(slug)}/tile-anims/frames?${Object.entries(query)
        .filter(([, value]) => value !== undefined)
        .map(([key, value]) => `${key}=${value}`)
        .join("&")}`,
    ),
  getTileAnimPreview: (slug: string, tileset: number, chapter?: number) =>
    request<TileAnimPreview>(
      "GET",
      `${project(slug)}/tile-anims/preview?tileset=${tileset}${chapter === undefined ? "" : `&chapter=${chapter}`}`,
    ),
  getProjectTilesets: (slug: string) =>
    request<Array<TilesetInfo & { terrain: number[] }>>("GET", `${project(slug)}/tilesets`),
  getTilesetGraphics: (slug: string, tileset: number) =>
    request<TilesetGraphics>("GET", `${project(slug)}/tilesets/${tileset}/graphics`),
  putTilesetGraphics: (slug: string, tileset: number, body: { name?: string; previewBank?: number }) =>
    request<TilesetGraphics>("PUT", `${project(slug)}/tilesets/${tileset}/graphics`, body),
  /** Deletes a cloned tileset, or restores a vanilla one's graphics. */
  deleteTilesetGraphics: (slug: string, tileset: number) =>
    request<{ deleted: number }>("DELETE", `${project(slug)}/tilesets/${tileset}/graphics`),
  exportTilesetSheet: (slug: string, tileset: number, sheet: TilesetSheet, overwrite = false) =>
    request<{ file: string; path: string }>("POST", `${project(slug)}/tilesets/${tileset}/export`, { sheet, overwrite }),
  cloneTileset: (slug: string, tileset: number, name?: string) =>
    request<TilesetGraphics>("POST", `${project(slug)}/tilesets/${tileset}/clone`, { name }),
  getBrushes: (slug: string, tileset: number) => request<Brush[]>("GET", `${project(slug)}/tilesets/${tileset}/brushes`),
  getTerrainNames: (slug: string) => request<string[]>("GET", `${project(slug)}/terrain-names`),
  getBackgrounds: () => request<Array<{ id: number; key: string; name: string }>>("GET", "/backgrounds"),
  getTerrains: (slug: string) => request<TerrainsData>("GET", `${project(slug)}/terrains`),
  putTerrains: (slug: string, terrains: TerrainsData["terrains"]) =>
    request<TerrainsData>("PUT", `${project(slug)}/terrains`, { terrains }),
  getTilesetConfig: (slug: string, tileset: number) =>
    request<TilesetConfig>("GET", `${project(slug)}/tileset-configs/${tileset}`),
  putTilesetConfig: (slug: string, tileset: number, config: Pick<TilesetConfig, "terrain" | "brushes">) =>
    request<TilesetConfig>("PUT", `${project(slug)}/tileset-configs/${tileset}`, config),
  getTilesetPalette: (slug: string, tileset: number) =>
    request<TilesetPalette>("GET", `${project(slug)}/tileset-palettes/${tileset}`),
  putTilesetPalette: (slug: string, tileset: number, colors: string[] | null) =>
    request<TilesetPalette>("PUT", `${project(slug)}/tileset-palettes/${tileset}`, { colors }),
};

export const assetUrl = {
  tileset: (id: number, slug?: string | null, rev?: number) => {
    const base = slug ? `/api/projects/${encodeURIComponent(slug)}/tilesets/${id}.png` : `/api/tilesets/${id}.png`;
    return rev ? `${base}?v=${rev}` : base;
  },
  mapSprite: (id: number, faction: "player" | "enemy" | "npc", slug?: string | null, rev?: number, frame?: number) => {
    const base = slug ? `/api/projects/${encodeURIComponent(slug)}/sprites/map/${id}.png` : `/api/sprites/map/${id}.png`;
    const params = [`faction=${faction}`, frame ? `frame=${frame}` : "", rev ? `v=${rev}` : ""].filter(Boolean).join("&");
    return `${base}?${params}`;
  },
  battleAnim: (animId: number, faction: "player" | "enemy" | "npc", mode = 8) =>
    `/api/sprites/battle/${animId}.png?faction=${faction}&mode=${mode}`,
  spriteMovingStrip: (spriteId: number, faction: "player" | "enemy" | "npc", slug: string, classId?: number, rev?: number) => {
    const params = [`faction=${faction}`, classId ? `classId=${classId}` : "", rev ? `v=${rev}` : ""].filter(Boolean).join("&");
    return `/api/projects/${encodeURIComponent(slug)}/sprites/${spriteId}/moving.png?${params}`;
  },
  movingSpriteStrip: (classId: number, faction: "player" | "enemy" | "npc", slug?: string | null, rev?: number) => {
    const base = slug
      ? `/api/projects/${encodeURIComponent(slug)}/sprites/moving/${classId}.png`
      : `/api/sprites/moving/${classId}.png`;
    const params = [`faction=${faction}`, rev ? `v=${rev}` : ""].filter(Boolean).join("&");
    return `${base}?${params}`;
  },
  portrait: (id: number, slug?: string | null, mini = false, rev?: number) => {
    const base = slug ? `/api/projects/${encodeURIComponent(slug)}/portraits/${id}.png` : `/api/portraits/${id}.png`;
    const params = [mini ? "mini=1" : "", rev ? `v=${rev}` : ""].filter(Boolean).join("&");
    return params ? `${base}?${params}` : base;
  },
  projectIcon: (id: number, slug: string, rev?: number) =>
    `/api/projects/${encodeURIComponent(slug)}/icons/${id}.png${rev ? `?v=${rev}` : ""}`,
  itemIcon: (id: number) => `/api/icons/item/${id}.png`,
  affinityIcon: (id: number) => `/api/icons/affinity/${id}.png`,
  background: (id: number) => `/api/backgrounds/${id}.png`,
};
