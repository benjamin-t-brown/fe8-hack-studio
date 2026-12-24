/**
 * Game-icons.net SVG icons (CC BY 3.0 — Lorc & Delapouite, https://game-icons.net/).
 * Self-hosted locally with currentColor fills; zero external CDN/runtime dependencies.
 */

import folderSvg from "./game-icons/folder.svg?raw";
import folderOpenSvg from "./game-icons/folderOpen.svg?raw";
import mapSvg from "./game-icons/map.svg?raw";
import renameSvg from "./game-icons/rename.svg?raw";
import selectSvg from "./game-icons/select.svg?raw";
import brushSvg from "./game-icons/brush.svg?raw";
import rectSvg from "./game-icons/rect.svg?raw";
import fillSvg from "./game-icons/fill.svg?raw";
import pickSvg from "./game-icons/pick.svg?raw";
import unitSvg from "./game-icons/unit.svg?raw";
import triggerSvg from "./game-icons/trigger.svg?raw";
import portalSvg from "./game-icons/portal.svg?raw";
import blockSvg from "./game-icons/block.svg?raw";
import undoSvg from "./game-icons/undo.svg?raw";
import redoSvg from "./game-icons/redo.svg?raw";

export type IconName =
  | "folder"
  | "folderOpen"
  | "map"
  | "rename"
  | "select"
  | "brush"
  | "rect"
  | "fill"
  | "pick"
  | "unit"
  | "trigger"
  | "portal"
  | "block"
  | "undo"
  | "redo";

const ICONS: Record<IconName, string> = {
  folder: folderSvg,
  folderOpen: folderOpenSvg,
  map: mapSvg,
  rename: renameSvg,
  select: selectSvg,
  brush: brushSvg,
  rect: rectSvg,
  fill: fillSvg,
  pick: pickSvg,
  unit: unitSvg,
  trigger: triggerSvg,
  portal: portalSvg,
  block: blockSvg,
  undo: undoSvg,
  redo: redoSvg,
};

export function feIcon(name: IconName, size = 18): HTMLSpanElement {
  const wrap = document.createElement("span");
  wrap.className = `fe-icon fe-icon--${name}`;
  wrap.style.width = `${size}px`;
  wrap.style.height = `${size}px`;
  wrap.innerHTML = ICONS[name];
  return wrap;
}
