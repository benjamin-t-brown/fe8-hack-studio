/**
 * Lightweight per-project localStorage persistence for view state (selected
 * entity, active sub-tab, filters, preview scale, animation mode, etc.) so
 * refreshing the browser returns the user to the exact place they left off.
 */

const PREFIX = "fe-studio:view:";

const keyOf = (slug: string, view: string) => `${PREFIX}${slug}:${view}`;

export function loadViewState<T extends Record<string, unknown>>(slug: string, view: string, defaults: T): T {
  try {
    const raw = window.localStorage.getItem(keyOf(slug, view));
    if (!raw) return { ...defaults };
    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return { ...defaults };
    return { ...defaults, ...(parsed as Partial<T>) };
  } catch {
    return { ...defaults };
  }
}

export function saveViewState<T extends Record<string, unknown>>(slug: string, view: string, state: T): void {
  try {
    window.localStorage.setItem(keyOf(slug, view), JSON.stringify(state));
  } catch {
    // Ignore storage quota / private mode errors.
  }
}

export function dropPersistedState(slug: string): void {
  try {
    const prefix = `${PREFIX}${slug}:`;
    const keys: string[] = [];
    for (let i = 0; i < window.localStorage.length; i++) {
      const k = window.localStorage.key(i);
      if (k && k.startsWith(prefix)) keys.push(k);
    }
    for (const k of keys) window.localStorage.removeItem(k);
  } catch {
    // Ignore storage errors.
  }
}
