/**
 * Cardinal-bitmask terrain auto-tiling. Pure functions, no imports, so
 * server/test_server.py can run this file directly with Node.
 *
 * Brush tile tables (16 entries, indexed by the N/E/S/W mask of joined
 * neighbours) come from GET /api/tilesets/{id}/brushes.
 */

export interface Brush {
  id: string;
  name: string;
  /** Terrain ids this brush owns (and re-tiles). */
  paints: number[];
  /** Terrain ids its tiles visually connect to. */
  joins: number[];
  tiles: number[];
  /** "project" for a custom brush, "base" for one learned from vanilla maps. */
  source?: "base" | "project";
}

export interface Grid {
  width: number;
  height: number;
  /** Row-major 16-bit map tile values (metatile index * 4). */
  tiles: number[];
}

export const NORTH = 1;
export const EAST = 2;
export const SOUTH = 4;
export const WEST = 8;

const NEIGHBOURS: ReadonlyArray<readonly [number, number, number]> = [
  [NORTH, 0, -1],
  [EAST, 1, 0],
  [SOUTH, 0, 1],
  [WEST, -1, 0],
];

export type TerrainOf = (tile: number) => number;

const inside = (grid: Grid, x: number, y: number) => x >= 0 && y >= 0 && x < grid.width && y < grid.height;

/** N/E/S/W mask of neighbours the brush joins to; off-map counts as joined. */
export function neighbourMask(grid: Grid, x: number, y: number, brush: Brush, terrainOf: TerrainOf): number {
  let mask = 0;
  for (const [bit, dx, dy] of NEIGHBOURS) {
    const nx = x + dx;
    const ny = y + dy;
    if (!inside(grid, nx, ny) || brush.joins.includes(terrainOf(grid.tiles[ny * grid.width + nx]))) mask |= bit;
  }
  return mask;
}

export function brushOfTile(tile: number, brushes: Brush[], terrainOf: TerrainOf): Brush | undefined {
  const terrain = terrainOf(tile);
  return brushes.find((b) => b.paints.includes(terrain));
}

/**
 * Paint `brush` on the given cells (mutates grid.tiles). Painted cells are
 * resolved from their neighbours; an orthogonal neighbour is re-resolved only
 * when the paint changed whether it joins the painted cell, so hand-placed
 * accent tiles elsewhere survive.
 */
export function paintTerrain(
  grid: Grid,
  cells: ReadonlyArray<readonly [number, number]>,
  brush: Brush,
  brushes: Brush[],
  terrainOf: TerrainOf,
): void {
  const before = new Map<number, number>();
  for (const [x, y] of cells) {
    if (!inside(grid, x, y)) continue;
    const at = y * grid.width + x;
    if (!before.has(at)) before.set(at, terrainOf(grid.tiles[at]));
    // Placeholder with the right terrain, so masks below see the final shape.
    grid.tiles[at] = brush.tiles[0];
  }

  const resolve = (at: number, owner: Brush) => {
    const mask = neighbourMask(grid, at % grid.width, Math.floor(at / grid.width), owner, terrainOf);
    grid.tiles[at] = owner.tiles[mask];
  };

  const neighbours = new Map<number, Brush>();
  for (const [at, old] of before) {
    const x = at % grid.width;
    const y = Math.floor(at / grid.width);
    for (const [, dx, dy] of NEIGHBOURS) {
      const nx = x + dx;
      const ny = y + dy;
      const next = ny * grid.width + nx;
      if (!inside(grid, nx, ny) || before.has(next)) continue;
      const owner = brushOfTile(grid.tiles[next], brushes, terrainOf);
      if (owner && owner.joins.includes(old) !== owner.joins.includes(terrainOf(grid.tiles[at]))) {
        neighbours.set(next, owner);
      }
    }
  }
  for (const at of before.keys()) resolve(at, brush);
  for (const [at, owner] of neighbours) resolve(at, owner);
}

/** 4-connected region around (x, y) whose tiles share `key(tile)`. */
export function floodRegion(grid: Grid, x: number, y: number, key: (tile: number) => number): Array<[number, number]> {
  if (!inside(grid, x, y)) return [];
  const want = key(grid.tiles[y * grid.width + x]);
  const seen = new Set([y * grid.width + x]);
  const queue: Array<[number, number]> = [[x, y]];
  for (let i = 0; i < queue.length; i++) {
    const [cx, cy] = queue[i];
    for (const [, dx, dy] of NEIGHBOURS) {
      const nx = cx + dx;
      const ny = cy + dy;
      const at = ny * grid.width + nx;
      if (inside(grid, nx, ny) && !seen.has(at) && key(grid.tiles[at]) === want) {
        seen.add(at);
        queue.push([nx, ny]);
      }
    }
  }
  return queue;
}

// ---------- On-disk grid format (legend + rows) ----------

export interface EncodedGrid {
  width: number;
  height: number;
  legend: Record<string, number>;
  rows: string[];
}

export function decodeGrid(map: EncodedGrid): Grid {
  const tiles = map.rows.flatMap((row) => Array.from(row, (c) => map.legend[c]));
  return { width: map.width, height: map.height, tiles };
}

/** Printable ASCII (no quote/backslash) first, then Latin Extended and beyond. */
function* legendChars(): Generator<string> {
  yield ".";
  for (const [from, to] of [[0x41, 0x5b], [0x61, 0x7b], [0x30, 0x3a], [0xc0, 0xd800]]) {
    for (let code = from; code < to; code++) yield String.fromCharCode(code);
  }
}

/** Encode a grid, keeping the previous legend's characters for clean diffs. */
export function encodeGrid(grid: Grid, previous: Record<string, number> = {}): EncodedGrid {
  const used = new Set(grid.tiles);
  const charOf = new Map<number, string>();
  const legend: Record<string, number> = {};
  for (const [c, tile] of Object.entries(previous)) {
    if (used.has(tile) && !charOf.has(tile)) {
      charOf.set(tile, c);
      legend[c] = tile;
    }
  }
  const chars = legendChars();
  for (const tile of used) {
    if (charOf.has(tile)) continue;
    let next = chars.next().value as string;
    while (next in legend) next = chars.next().value as string;
    charOf.set(tile, next);
    legend[next] = tile;
  }
  const rows: string[] = [];
  for (let y = 0; y < grid.height; y++) {
    rows.push(grid.tiles.slice(y * grid.width, (y + 1) * grid.width).map((t) => charOf.get(t)).join(""));
  }
  return { width: grid.width, height: grid.height, legend, rows };
}

/** Resize keeping the top-left corner; new cells get `fill`. */
export function resizeGrid(grid: Grid, width: number, height: number, fill: number): Grid {
  const tiles: number[] = [];
  for (let y = 0; y < height; y++) {
    for (let x = 0; x < width; x++) {
      tiles.push(x < grid.width && y < grid.height ? grid.tiles[y * grid.width + x] : fill);
    }
  }
  return { width, height, tiles };
}
