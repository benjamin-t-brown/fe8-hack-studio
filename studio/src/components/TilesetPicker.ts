/**
 * Visual FE8 Tileset & Palette Picker with live pixel-art sheet previews.
 * Reused in both the New Map modal and Map Editor -> Meta -> Change Tileset modal.
 */
import { assetUrl, TilesetInfo } from "../api";
import { loadImage } from "./MapCanvas";
import { el, feBadge } from "../ui/components";

/** Render a crisp cropped sample (10x5 metatiles = 160x80) of a tileset PNG. */
export function feTilesetPreview(tilesetId: number, width = 160, height = 80, slug?: string | null): HTMLCanvasElement {
  const canvas = el("canvas", {
    class: "fe-tileset-thumb",
    width: String(width),
    height: String(height),
  });
  const ctx = canvas.getContext("2d")!;
  ctx.imageSmoothingEnabled = false;
  const img = loadImage(assetUrl.tileset(tilesetId, slug));
  const draw = () => {
    ctx.clearRect(0, 0, width, height);
    ctx.imageSmoothingEnabled = false;
    // Crop top-left 160x80 (10x5 metatiles, skipping tile 0 row if mostly blank by starting at y=16)
    ctx.drawImage(img, 0, 16, 160, 80, 0, 0, width, height);
  };
  if (img.complete && img.naturalWidth > 0) draw();
  else img.addEventListener("load", draw, { once: true });
  return canvas;
}

export function feTilesetPicker(opts: {
  tilesets: TilesetInfo[];
  selectedId: number;
  /** Project whose tileset edits and clones the previews show. */
  slug?: string | null;
  onSelect: (tileset: TilesetInfo) => void;
}): HTMLElement {
  let selectedId = opts.selectedId;
  const grid = el("div", { class: "fe-tileset-picker" });

  const render = () => {
    grid.replaceChildren(
      ...opts.tilesets.map((t) => {
        const isSel = t.id === selectedId;
        const chList = t.chapters.slice(0, 4).map((c) => `Ch${c}`).join(", ");
        return el(
          "button",
          {
            type: "button",
            class: isSel ? "fe-tileset-card is-selected" : "fe-tileset-card",
            onClick: () => {
              selectedId = t.id;
              opts.onSelect(t);
              render();
            },
          },
          feTilesetPreview(t.id, 160, 80, opts.slug),
          el(
            "div",
            { class: "fe-tileset-card__meta" },
            el("strong", {}, t.name ?? `Tileset ${t.id}`),
            t.custom ? feBadge("CUSTOM", "saphryn") : feBadge(`PAL ${t.palette}`, isSel ? "gold" : "flag"),
          ),
          el("div", { class: "fe-tileset-card__sub" }, t.custom ? `Tileset ${t.id}, cloned from ${t.sourceTilesetId}` : chList ? `Used in ${chList}` : `obj ${t.obj1} / cfg ${t.config}`),
        );
      }),
    );
  };
  render();
  return grid;
}
