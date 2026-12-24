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
  tilesets: Array<{ id: number }>;
  units: Array<{ key: string; class: number; portrait?: number }>;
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
  getCatalog: (slug: string) => request<Catalog>("GET", `${project(slug)}/catalog`),
};

export const assetUrl = {
  mapSprite: (id: number, faction: "player" | "enemy" | "npc") => `/api/sprites/map/${id}.png?faction=${faction}`,
  portrait: (id: number) => `/api/portraits/${id}.png`,
  itemIcon: (id: number) => `/api/icons/item/${id}.png`,
  affinityIcon: (id: number) => `/api/icons/affinity/${id}.png`,
};
