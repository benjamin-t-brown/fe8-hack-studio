import { BattleAnimFrames } from "../api";
import { el, feBadge, feButton } from "../ui/components";

export interface ReelFrame {
  frame: number;
  duration: number;
}

export interface FrameReelOptions {
  modeName: string;
  frames: ReelFrame[];
  strikeFrame: number | null;
  maxCell: number;
  preview: BattleAnimFrames | null;
  selectedIndex: number;
  scrollLeft: number;
  onSelect: (index: number) => void;
  onScroll: (scrollLeft: number) => void;
  onSave: (body: { frames?: ReelFrame[]; strikeFrame?: number }, nextSelected: number) => void;
}

export interface FrameReelHandle {
  element: HTMLElement;
  setPlayhead: (index: number) => void;
}

/**
 * Horizontal filmstrip timeline for editing battle-animation frame sequences
 * (cell index, 60fps tick duration, strike frame, reorder, duplicate, delete).
 */
export function createFrameReel(opts: FrameReelOptions): FrameReelHandle {
  const { modeName, frames, strikeFrame, maxCell, preview, onSelect, onScroll, onSave } = opts;
  const selected = Math.max(0, Math.min(frames.length - 1, opts.selectedIndex));
  const totalTicks = frames.reduce((sum, f) => sum + Math.max(1, f.duration), 0);
  const cards: HTMLElement[] = [];

  const strip = el("div", { class: "fe-reel-strip" });
  frames.forEach((step, idx) => {
    const thumbSrc = preview?.images[preview.frames[idx]?.image ?? -1] ?? "";
    const isStrike = strikeFrame === idx;
    const card = el(
      "button",
      {
        type: "button",
        class: `fe-reel-card${idx === selected ? " is-selected" : ""}${isStrike ? " is-strike" : ""}`,
        title: `Step #${idx} — Cell ${step.frame}, ${step.duration} ticks${isStrike ? " (Strike Frame)" : ""}`,
        onClick: () => onSelect(idx),
      },
      el(
        "div",
        { class: "fe-reel-card__top" },
        el("span", { class: "fe-reel-card__idx" }, `#${idx}`),
        isStrike ? el("span", { class: "fe-reel-card__hit" }, "HIT") : null,
      ),
      el(
        "div",
        { class: "fe-reel-card__thumb" },
        thumbSrc
          ? el("img", { src: thumbSrc, alt: `Step ${idx}`, loading: "lazy" })
          : el("span", { class: "fe-script-note" }, `C${step.frame}`),
      ),
      el("div", { class: "fe-reel-card__meta" }, `C${step.frame} · ${step.duration}t`),
    );
    cards.push(card);
    strip.append(card);
  });

  strip.addEventListener("scroll", () => onScroll(strip.scrollLeft));
  queueMicrotask(() => {
    strip.scrollLeft = opts.scrollLeft;
  });

  const cur = frames[selected];
  const cellInput = el("input", {
    class: "fe-input",
    type: "number",
    min: "0",
    max: String(Math.max(0, maxCell)),
    style: "width: 68px;",
  });
  cellInput.value = String(cur.frame);

  const ticksInput = el("input", {
    class: "fe-input",
    type: "number",
    min: "1",
    max: "255",
    style: "width: 68px;",
  });
  ticksInput.value = String(cur.duration);

  const commitStep = (patch: Partial<ReelFrame>) => {
    const next = frames.map((f, i) => (i === selected ? { ...f, ...patch } : { ...f }));
    onSave({ frames: next }, selected);
  };

  cellInput.addEventListener("change", () => {
    const val = Math.max(0, Math.min(Math.max(0, maxCell), Math.round(Number(cellInput.value)) || 0));
    commitStep({ frame: val });
  });
  ticksInput.addEventListener("change", () => {
    const val = Math.max(1, Math.min(255, Math.round(Number(ticksInput.value)) || 1));
    commitStep({ duration: val });
  });

  const move = (delta: -1 | 1) => {
    const target = selected + delta;
    if (target < 0 || target >= frames.length) return;
    const next = frames.map((f) => ({ ...f }));
    [next[selected], next[target]] = [next[target], next[selected]];
    const nextStrike =
      strikeFrame === selected ? target : strikeFrame === target ? selected : undefined;
    onSave(nextStrike !== undefined ? { frames: next, strikeFrame: nextStrike } : { frames: next }, target);
  };

  const duplicate = () => {
    const next = frames.map((f) => ({ ...f }));
    next.splice(selected + 1, 0, { ...cur });
    const nextStrike =
      strikeFrame !== null && strikeFrame > selected ? strikeFrame + 1 : undefined;
    onSave(nextStrike !== undefined ? { frames: next, strikeFrame: nextStrike } : { frames: next }, selected + 1);
  };

  const remove = () => {
    if (frames.length <= 1) return;
    const next = frames.filter((_, i) => i !== selected).map((f) => ({ ...f }));
    const nextSelected = Math.min(selected, next.length - 1);
    let nextStrike: number | undefined;
    if (strikeFrame !== null) {
      if (strikeFrame > selected) nextStrike = strikeFrame - 1;
      else if (strikeFrame === selected) nextStrike = Math.min(strikeFrame, next.length - 1);
    }
    onSave(nextStrike !== undefined ? { frames: next, strikeFrame: nextStrike } : { frames: next }, nextSelected);
  };

  const editorBar = el(
    "div",
    { class: "fe-reel-controls" },
    el("strong", {}, `Step #${selected}`),
    el("label", { class: "fe-reel-field" }, el("span", { class: "fe-label" }, "Cell"), cellInput),
    el("label", { class: "fe-reel-field" }, el("span", { class: "fe-label" }, "Ticks"), ticksInput),
    feButton("-1t", {
      variant: "icon",
      title: "Decrease duration by 1 tick",
      disabled: cur.duration <= 1,
      onClick: () => commitStep({ duration: Math.max(1, cur.duration - 1) }),
    }),
    feButton("+1t", {
      variant: "icon",
      title: "Increase duration by 1 tick",
      disabled: cur.duration >= 255,
      onClick: () => commitStep({ duration: Math.min(255, cur.duration + 1) }),
    }),
    feButton(strikeFrame === selected ? "★ Strike Frame" : "Set Strike", {
      variant: "gold",
      active: strikeFrame === selected,
      title: "Mark this step as the hit/damage strike frame in anim.json",
      onClick: () => onSave({ strikeFrame: selected }, selected),
    }),
    feButton("◀", {
      variant: "icon",
      title: "Move step left",
      disabled: selected === 0,
      onClick: () => move(-1),
    }),
    feButton("▶", {
      variant: "icon",
      title: "Move step right",
      disabled: selected === frames.length - 1,
      onClick: () => move(1),
    }),
    feButton("+ Dup", {
      title: "Duplicate this frame step after it",
      onClick: duplicate,
    }),
    feButton("✕", {
      variant: "danger",
      title: "Remove this frame step",
      disabled: frames.length <= 1,
      onClick: remove,
    }),
  );

  const element = el(
    "div",
    { class: "fe-reel" },
    el(
      "div",
      { class: "fe-reel-header" },
      el("span", { class: "fe-label" }, `${modeName} Frame Reel (saved to anim.json)`),
      feBadge(`${frames.length} steps · ${totalTicks} ticks (${(totalTicks / 60).toFixed(2)}s)`, "flag"),
    ),
    strip,
    editorBar,
  );

  let playingIdx = -1;
  const setPlayhead = (index: number) => {
    if (playingIdx >= 0 && cards[playingIdx]) cards[playingIdx].classList.remove("is-playing");
    playingIdx = index;
    if (playingIdx >= 0 && cards[playingIdx]) cards[playingIdx].classList.add("is-playing");
  };

  return { element, setPlayhead };
}
