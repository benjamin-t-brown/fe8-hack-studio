import type { Grid } from "../autotile";
import blockSvg from "../ui/game-icons/block.svg?raw";
import portalSvg from "../ui/game-icons/portal.svg?raw";
import triggerSvg from "../ui/game-icons/trigger.svg?raw";

/** Where a unit's standing sprite goes, in canvas pixels. Sprites up to 32px wide sit on
 * the anchor tile; giant ones (48×48, 64×64) are centred over the whole footprint, as in game. */
function spriteRect(
  unit: { x: number; y: number; width?: number; height?: number },
  image: HTMLImageElement,
  size: number,
) {
  const giant = image.naturalWidth > 32;
  const across = giant ? (unit.width ?? 1) : 1;
  const down = giant ? (unit.height ?? 1) : 1;
  const width = (image.naturalWidth * size) / 16;
  const height = (image.naturalHeight * size) / 16;
  return { x: (unit.x + across / 2) * size - width / 2, y: (unit.y + down) * size - height, width, height };
}

/** Canvas renderer for one map floor: real FE8 metatiles, unit sprites and overlays. */

export interface Cell {
  x: number;
  y: number;
}

export interface Rect {
  x1: number;
  y1: number;
  x2: number;
  y2: number;
}

export interface CanvasScene {
  grid: Grid;
  /** 512x512 sheet of 32x32 metatiles. */
  sheet: HTMLImageElement;
  terrain: number[];
  zoom: number;
  showGrid: boolean;
  showTriggers: boolean;
  showMarkers?: boolean;
  showTerrain: boolean;
  showUnitNames?: boolean;
  /** Current frame of the animated tiles: a sheet like `sheet` holding only `metatiles`. */
  animation?: { sheet: HTMLImageElement; metatiles: Set<number> } | null;
  units: Array<Cell & { name?: string; sprite: string | null; enemy: boolean; faction?: "player" | "enemy" | "npc"; selected: boolean; reinforcement?: boolean; width?: number; height?: number }>;
  areas: Array<Rect & { selected: boolean }>;
  switches: Array<Cell & { selected: boolean }>;
  markers?: Array<Cell & { name: string; selected?: boolean }>;
  teleporters: Array<Cell & { pair: number }>;
  blocks: Cell[];
  selected: Cell | null;
  preview: Rect | null;
  hover: Cell | null;
}

export interface MapCanvasHandlers {
  down: (cell: Cell, button: number) => void;
  drag: (cell: Cell) => void;
  hover: (cell: Cell | null) => void;
  up: () => void;
}

const images = new Map<string, HTMLImageElement>();
const listeners = new Set<() => void>();

/** Cached image; every live canvas redraws once it arrives. */
export function loadImage(src: string): HTMLImageElement {
  let image = images.get(src);
  if (!image) {
    image = new Image();
    image.addEventListener("load", () => listeners.forEach((redraw) => redraw()));
    image.addEventListener("error", () => images.delete(src));
    image.src = src;
    images.set(src, image);
  }
  return image;
}

/** Drop cached images matching a URL prefix (e.g. after a palette edit). */
export function dropImages(prefix: string): void {
  for (const key of [...images.keys()]) {
    if (key.startsWith(prefix)) images.delete(key);
  }
}

const icon = (svg: string, color: string) =>
  loadImage(`data:image/svg+xml,${encodeURIComponent(svg.replaceAll("currentColor", color).replace("<svg ", '<svg width="64" height="64" '))}`);

const ready = (image: HTMLImageElement) => image.complete && image.naturalWidth > 0;

export function drawMetatile(
  context: CanvasRenderingContext2D,
  sheet: HTMLImageElement,
  tile: number,
  x: number,
  y: number,
  size: number,
): void {
  if (!ready(sheet)) return;
  const index = tile >> 2;
  context.imageSmoothingEnabled = false;
  context.drawImage(sheet, (index % 32) * 16, Math.floor(index / 32) * 16, 16, 16, x, y, size, size);
}

/** Stable, distinct overlay colour per terrain id. */
export const terrainColour = (id: number) => `hsla(${(id * 67) % 360}, 80%, 50%, 0.45)`;

export class MapCanvas {
  readonly element = document.createElement("canvas");
  private scene: CanvasScene | null = null;
  private dragging = false;
  private last: string | null = null;
  private readonly redraw = () => {
    if (!this.element.isConnected) listeners.delete(this.redraw);
    else if (this.scene) this.draw(this.scene);
  };

  constructor(handlers: MapCanvasHandlers) {
    const canvas = this.element;
    canvas.className = "fe-mapcanvas";
    canvas.addEventListener("contextmenu", (e) => e.preventDefault());
    canvas.addEventListener("pointerdown", (e) => {
      if (e.button !== 0 && e.button !== 2) return;
      const cell = this.cellAt(e);
      if (!cell) return;
      canvas.setPointerCapture(e.pointerId);
      this.dragging = true;
      this.last = `${cell.x},${cell.y}`;
      handlers.down(cell, e.button);
    });
    canvas.addEventListener("pointermove", (e) => {
      const cell = this.cellAt(e);
      const key = cell ? `${cell.x},${cell.y}` : null;
      if (key === this.last) return;
      this.last = key;
      if (cell && this.dragging) handlers.drag(cell);
      handlers.hover(cell);
    });
    const end = () => {
      if (!this.dragging) return;
      this.dragging = false;
      handlers.up();
    };
    canvas.addEventListener("pointerup", end);
    canvas.addEventListener("pointercancel", end);
    canvas.addEventListener("pointerleave", () => {
      if (this.dragging) return;
      this.last = null;
      handlers.hover(null);
    });
  }

  private cellAt(e: PointerEvent): Cell | null {
    if (!this.scene) return null;
    const box = this.element.getBoundingClientRect();
    const size = 16 * this.scene.zoom;
    const x = Math.floor((e.clientX - box.left) / size);
    const y = Math.floor((e.clientY - box.top) / size);
    const { width, height } = this.scene.grid;
    return x >= 0 && y >= 0 && x < width && y < height ? { x, y } : null;
  }

  draw(scene: CanvasScene): void {
    this.scene = scene;
    listeners.add(this.redraw);
    const { grid, zoom } = scene;
    const size = 16 * zoom;
    const canvas = this.element;
    if (canvas.width !== grid.width * size || canvas.height !== grid.height * size) {
      canvas.width = grid.width * size;
      canvas.height = grid.height * size;
    }
    const context = canvas.getContext("2d")!;
    context.imageSmoothingEnabled = false;
    context.fillStyle = "#101830";
    context.fillRect(0, 0, canvas.width, canvas.height);

    grid.tiles.forEach((tile, at) => {
      const x = (at % grid.width) * size;
      const y = Math.floor(at / grid.width) * size;
      drawMetatile(context, scene.sheet, tile, x, y, size);
      if (scene.animation?.metatiles.has(tile >> 2)) drawMetatile(context, scene.animation.sheet, tile, x, y, size);
      if (scene.showTerrain) {
        context.fillStyle = terrainColour(scene.terrain[tile >> 2] ?? 0);
        context.fillRect(x, y, size, size);
      }
    });

    if (scene.showGrid) {
      context.fillStyle = "rgba(10, 15, 32, 0.45)";
      for (let x = 1; x < grid.width; x++) context.fillRect(x * size, 0, 1, canvas.height);
      for (let y = 1; y < grid.height; y++) context.fillRect(0, y * size, canvas.width, 1);
    }

    const box = (rect: Rect, stroke: string, fill?: string) => {
      const x = rect.x1 * size;
      const y = rect.y1 * size;
      const width = (rect.x2 - rect.x1 + 1) * size;
      const height = (rect.y2 - rect.y1 + 1) * size;
      if (fill) {
        context.fillStyle = fill;
        context.fillRect(x, y, width, height);
      }
      context.strokeStyle = stroke;
      context.lineWidth = Math.max(2, zoom);
      context.strokeRect(x + 1, y + 1, width - 2, height - 2);
    };
    const marker = (cell: Cell, image: HTMLImageElement) => {
      if (ready(image)) context.drawImage(image, cell.x * size + size / 8, cell.y * size + size / 8, size * 0.75, size * 0.75);
    };
    const cellBox = (cell: Cell) => ({ x1: cell.x, y1: cell.y, x2: cell.x, y2: cell.y });

    for (const block of scene.blocks) {
      box(cellBox(block), "#e0b038", "rgba(156, 130, 82, 0.55)");
      marker(block, icon(blockSvg, "#fbf4dc"));
    }
    for (const pad of scene.teleporters) {
      box(cellBox(pad), "#70e8ff", "rgba(36, 184, 216, 0.35)");
      marker(pad, icon(portalSvg, "#ffffff"));
      context.fillStyle = "#ffffff";
      context.font = `${5 * zoom + 4}px Silkscreen, monospace`;
      context.fillText(String(pad.pair), pad.x * size + 2, (pad.y + 1) * size - 2);
    }
    if (scene.showTriggers) {
      for (const area of scene.areas) {
        box(area, area.selected ? "#ffe878" : "#b080f0", "rgba(116, 72, 184, 0.35)");
      }
      for (const lever of scene.switches) {
        box(cellBox(lever), lever.selected ? "#ffe878" : "#f09030", "rgba(196, 108, 32, 0.35)");
        marker(lever, icon(triggerSvg, "#ffffff"));
      }
    }

    // Standing sprites are anchored to the bottom centre of their tile or footprint.
    for (const unit of [...scene.units].sort((a, b) => a.y - b.y)) {
      // A multi-tile unit is outlined over every covered tile; (x, y) is its top-left anchor.
      const width = unit.width ?? 1;
      const height = unit.height ?? 1;
      if (width > 1 || height > 1) {
        const colour = unit.faction === "npc" ? "88, 224, 120" : unit.enemy ? "255, 136, 96" : "112, 232, 255";
        box(
          { x1: unit.x, y1: unit.y, x2: unit.x + width - 1, y2: unit.y + height - 1 },
          unit.selected ? "#ffe878" : `rgba(${colour}, 0.8)`,
          `rgba(${colour}, 0.14)`,
        );
      } else if (unit.selected) box(cellBox(unit), "#ffe878");
      if (unit.reinforcement) {
        context.save();
        context.setLineDash([Math.max(2, zoom * 2), Math.max(2, zoom * 2)]);
        context.strokeStyle =
          unit.faction === "npc"
            ? "rgba(88, 224, 120, 0.85)"
            : unit.enemy
              ? "rgba(255, 136, 96, 0.85)"
              : "rgba(112, 232, 255, 0.85)";
        context.lineWidth = Math.max(1.5, zoom * 0.75);
        context.strokeRect(unit.x * size + 1, unit.y * size + 1, size - 2, size - 2);
        context.restore();
      }
      const image = unit.sprite ? loadImage(unit.sprite) : null;
      if (image && ready(image)) {
        const at = spriteRect(unit, image, size);
        context.save();
        if (unit.reinforcement) context.globalAlpha = 0.52;
        context.drawImage(image, at.x, at.y, at.width, at.height);
        context.restore();
      } else {
        // Sprite still loading, or a template whose class is unknown.
        box(cellBox(unit), unit.faction === "npc" ? "#4cd964" : unit.enemy ? "#ff6860" : "#60a4ff");
      }
    }

    if (scene.showMarkers && scene.markers?.length) {
      context.save();
      const fontSize = Math.max(9, Math.min(12, 7 + zoom * 2));
      context.font = `bold ${fontSize}px monospace`;
      context.textAlign = "center";
      context.textBaseline = "middle";
      const r = Math.max(4, Math.min(7, 2 + zoom * 2));
      for (const mk of scene.markers) {
        const cx = mk.x * size + size / 2;
        const cy = mk.y * size + size / 2;
        // Diamond pin
        context.beginPath();
        context.moveTo(cx, cy - r);
        context.lineTo(cx + r, cy);
        context.lineTo(cx, cy + r);
        context.lineTo(cx - r, cy);
        context.closePath();
        context.fillStyle = mk.selected ? "#ffe878" : "#24b8d8";
        context.fill();
        context.strokeStyle = "#0b1326";
        context.lineWidth = 1.5;
        context.stroke();
        // Compact label pill below pin
        const pillH = fontSize + 4;
        const pillW = Math.ceil(context.measureText(mk.name).width + 6);
        const lx = Math.max(pillW / 2 + 2, Math.min(canvas.width - pillW / 2 - 2, cx));
        const ly = Math.min(canvas.height - pillH - 2, cy + r + 2);
        context.fillStyle = "rgba(11, 19, 38, 0.88)";
        context.fillRect(lx - pillW / 2, ly, pillW, pillH);
        context.strokeStyle = mk.selected ? "#ffe878" : "#24b8d8";
        context.lineWidth = 1;
        context.strokeRect(lx - pillW / 2 + 0.5, ly + 0.5, pillW - 1, pillH - 1);
        context.fillStyle = "#e8f8ff";
        context.fillText(mk.name, lx, ly + pillH / 2 + 0.5);
      }
      context.restore();
    }

    if (scene.showUnitNames) {
      context.save();
      const fontSize = Math.max(10, Math.min(13, 8 + zoom * 2));
      context.font = `bold ${fontSize}px monospace`;
      context.textAlign = "center";
      context.textBaseline = "middle";
      const padX = 4;
      const pillH = fontSize + 4;
      for (const unit of scene.units) {
        if (!unit.name) continue;
        const image = unit.sprite ? loadImage(unit.sprite) : null;
        const at = image && ready(image) ? spriteRect(unit, image, size) : null;
        const textW = context.measureText(unit.name).width;
        const pillW = Math.ceil(textW + padX * 2);
        const cx = Math.max(pillW / 2 + 2, Math.min(canvas.width - pillW / 2 - 2, at ? at.x + at.width / 2 : unit.x * size + size / 2));
        const bottomY = Math.max(pillH + 2, (at ? at.y : unit.y * size) - 2);
        const topY = bottomY - pillH;
        const border = unit.faction === "npc" ? "#4cd964" : unit.enemy ? "#ff6860" : "#60a4ff";
        context.fillStyle = "rgba(15, 23, 46, 0.9)";
        context.fillRect(cx - pillW / 2, topY, pillW, pillH);
        context.strokeStyle = border;
        context.lineWidth = 1;
        context.strokeRect(cx - pillW / 2 + 0.5, topY + 0.5, pillW - 1, pillH - 1);
        context.fillStyle = "#fff8dc";
        context.fillText(unit.name, cx, topY + pillH / 2 + 0.5);
      }
      context.restore();
    }

    if (scene.selected) box(cellBox(scene.selected), "#ffffff");
    if (scene.preview) box(scene.preview, "#ffe878", "rgba(255, 232, 120, 0.25)");
    if (scene.hover) box(cellBox(scene.hover), "rgba(255, 255, 255, 0.7)");
  }
}
