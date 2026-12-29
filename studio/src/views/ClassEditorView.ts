/**
 * Class Editor: browse/edit all 127 FE8 classes with live 3-frame standing map
 * sprite previews, real extracted FE8 battle animation sprites per weapon type,
 * class card portraits, base stats, caps, growths, promotion gains, and weapon ranks.
 */
import { api, assetUrl, BattleAnimFrames, ClassCatalog, ClassFields, ProjectAssets } from "../api";
import { createFrameReel, FrameReelHandle } from "../components/FrameReel";
import { Child, el, feBadge, feButton, feEditorIconButton, feWindow, IconSelectOption, showConfirmModal, showIconPickerModal, showToast } from "../ui/components";
import { loadViewState, saveViewState } from "../ui/persist";

type Filter = "all" | "edited";
type Faction = "player" | "enemy" | "npc";
type AnimMode =
  | "map-idle"
  | "map-selected"
  | "walk-left"
  | "walk-right"
  | "walk-down"
  | "walk-up"
  | "battle-stand"
  | "battle-attack"
  | "battle-crit";

const ANIM_MODES: ReadonlyArray<[AnimMode, string]> = [
  ["map-idle", "Map Idle"],
  ["map-selected", "Map Selected"],
  ["walk-left", "Walk ←"],
  ["walk-right", "Walk →"],
  ["walk-down", "Walk ↓"],
  ["walk-up", "Walk ↑"],
  ["battle-stand", "Battle Stand"],
  ["battle-attack", "Battle Attack"],
  ["battle-crit", "Battle Crit"],
];

const FACTIONS: readonly Faction[] = ["player", "enemy", "npc"];
const STAGE_SCALES = [1, 1.5, 2, 3, 4] as const;
const WEAPON_TYPE_NAMES: Record<number, string> = {
  0: "Sword",
  1: "Lance",
  2: "Axe",
  3: "Bow",
  4: "Staff",
  5: "Anima",
  6: "Light",
  7: "Dark",
  9: "Disarmed",
  11: "Monster",
};
const WEAPON_RANK_NAMES = ["Sword", "Lance", "Axe", "Bow", "Staff", "Anima", "Light", "Dark"] as const;
const RANK_OPTIONS: Array<[number, string]> = [
  [0, "—"],
  [1, "E"],
  [31, "D"],
  [71, "C"],
  [121, "B"],
  [181, "A"],
  [251, "S"],
];
const BASE_KEYS = ["hp", "pow", "skl", "spd", "def", "res", "con", "mov"] as const;
const MAX_KEYS = ["hp", "pow", "skl", "spd", "def", "res", "con"] as const;
const GROWTH_KEYS = ["hp", "pow", "skl", "spd", "def", "res", "lck"] as const;
const PROMO_KEYS = ["hp", "pow", "skl", "spd", "def", "res"] as const;

const CLASS_ATTRIBUTES: Array<[number, string]> = [
  [0x00000001, "Mounted Aid"],
  [0x00000002, "Canto"],
  [0x00000004, "Steal"],
  [0x00000008, "Lockpick"],
  [0x00000010, "Dance"],
  [0x00000020, "Play"],
  [0x00000040, "Crit +15"],
  [0x00000100, "Promoted"],
  [0x00000400, "Mounted Icon"],
  [0x00000800, "Wyvern"],
  [0x00001000, "Pegasus"],
  [0x00002000, "Lord"],
  [0x00004000, "Female"],
];

const views = new Map<
  string,
  {
    selected: number;
    filter: Filter;
    query: string;
    faction: Faction;
    animMode: AnimMode;
    animIndex: number;
    playing: boolean;
    stageScale: number;
    hitOverrides: Record<string, { frame: number; pauseTicks: number }>;
  }
>();
let saving: Promise<unknown> = Promise.resolve();
export const classesSaved = (): Promise<unknown> => saving;

export function dropClassSession(slug: string): void {
  views.delete(slug);
}

/** Pre-select a class before switching to the Class Editor (e.g. from the Map Editor). */
export function selectClass(slug: string, classId: number): void {
  const existing = views.get(slug);
  if (existing) {
    existing.selected = classId;
    existing.filter = "all";
    existing.query = "";
    saveViewState(slug, "classes", existing);
    return;
  }
  const persisted = loadViewState(slug, "classes", {
    selected: classId,
    filter: "all" as Filter,
    query: "",
    faction: "player" as Faction,
    animMode: "battle-attack" as AnimMode,
    animIndex: 0,
    playing: true,
    stageScale: 2,
    hitOverrides: {} as Record<string, { frame: number; pauseTicks: number }>,
  });
  persisted.selected = classId;
  persisted.filter = "all";
  persisted.query = "";
  saveViewState(slug, "classes", persisted);
}

const fail = (error: unknown) => showToast(error instanceof Error ? error.message : String(error), "danger");
const hex = (id: number) => `0x${id.toString(16).toUpperCase().padStart(2, "0")}`;
const row = (...children: Child[]) => el("div", { class: "showcase-row", style: "gap: 8px; align-items: center;" }, ...children);
const field = (label: string, control: Node) =>
  el("div", { class: "fe-field" }, el("label", { class: "fe-label" }, label), control);

export function renderClassEditor(slug: string | null, ready: Promise<unknown>): HTMLElement {
  const root = el("div", { style: "padding: 14px;" }, feWindow("Class Editor", [el("p", {}, slug ? "Loading…" : "Open a project in Project Select first.")]));
  if (!slug) return root;
  void (async () => {
    await ready;
    await saving;
    const [classCatalog, assets] = await Promise.all([api.getClassCatalog(slug), api.getAssets(slug)]);
    if (!root.isConnected) return;
    mount(root, slug, classCatalog, assets);
  })().catch((error) => {
    root.replaceChildren(
      feWindow("Class Editor", [el("p", {}, `Could not load classes: ${error instanceof Error ? error.message : error}`)]),
    );
  });
  return root;
}

function mount(root: HTMLElement, slug: string, catalog: ClassCatalog, assets: ProjectAssets): void {
  const view =
    views.get(slug) ??
    loadViewState(slug, "classes", {
      selected: 15, // Mercenary
      filter: "all" as Filter,
      query: "",
      faction: "player" as Faction,
      animMode: "battle-attack" as AnimMode,
      animIndex: 0,
      playing: true,
      stageScale: 2,
      hitOverrides: {} as Record<string, { frame: number; pauseTicks: number }>,
    });
  views.set(slug, view);
  const persist = () => saveViewState(slug, "classes", view);

  const listHost = el("div", { class: "showcase-col", style: "gap: 8px;" });
  const detailHost = el("div", {});
  const cards = new Map<number, HTMLElement>();
  let listScrollTop = 0;
  let animTimer: number | null = null;
  let animRaf: number | null = null;
  let loadToken = 0;
  let spriteBust = 0;

  const stopAnim = () => {
    loadToken++;
    if (animTimer !== null) {
      window.clearTimeout(animTimer);
      animTimer = null;
    }
    if (animRaf !== null) {
      window.cancelAnimationFrame(animRaf);
      animRaf = null;
    }
  };

  const currentClass = () => catalog.classes.find((c) => c.id === view.selected) ?? catalog.classes[0];

  const savePatch = (id: number, patch: Partial<ClassFields> & { battleAnims?: Record<string, number> }) => {
    saving = saving
      .then(async () => {
        const updated = await api.putClass(slug, id, patch);
        const idx = catalog.classes.findIndex((c) => c.id === id);
        if (idx >= 0) catalog.classes[idx] = updated;
        renderList(true);
        renderDetail();
      })
      .catch(fail);
  };

  const classOptions = (): IconSelectOption[] => [
    { value: "0", label: "(None)", meta: "#0" },
    ...catalog.classes.map((c) => ({
      value: String(c.id),
      label: c.name,
      meta: `#${c.id}`,
      iconUrl: assetUrl.mapSprite(c.spriteId, view.faction, slug),
    })),
  ];

  const spriteOptions = (): IconSelectOption[] =>
    assets.sprites.map((s) => ({
      value: String(s.id),
      label: s.name,
      meta: `#${s.id}`,
      iconUrl: assetUrl.mapSprite(s.id, view.faction, slug),
    }));

  const renderDetail = () => {
    persist();
    stopAnim();
    const cls = currentClass();
    if (!cls) {
      detailHost.replaceChildren(feWindow("Class", [el("div", { class: "fe-script-note" }, "Select a class.")]));
      return;
    }

    const changeSpriteBtn = feButton("Change Map Sprite…", {
      onClick: () =>
        showIconPickerModal({
          title: `Choose Map Sprite for ${cls.name}`,
          options: spriteOptions(),
          value: String(cls.spriteId),
          iconScale: 2,
          placeholder: "Search map sprites…",
          onSelect: (val) => savePatch(cls.id, { spriteId: Number(val) }),
        }),
    });

    const cardPortrait = cls.defaultPortrait
      ? el(
          "div",
          { class: "showcase-col", style: "align-items: center; gap: 4px;" },
          el(
            "div",
            { class: "fe-asset-stage-box" },
            el("img", { src: assetUrl.portrait(cls.defaultPortrait, slug), alt: "Class Card", width: "80", height: "72" }),
          ),
          el("span", { class: "fe-script-note" }, `Class Card #${cls.defaultPortrait}`),
        )
      : null;
    const mapSpriteImg = el("img", { alt: `${cls.name} map sprite`, style: "zoom: 2; image-rendering: pixelated; display: block;" });
    const refreshMapSprite = () => {
      mapSpriteImg.src = assetUrl.mapSprite(cls.spriteId, view.faction, slug, spriteBust || undefined, 0);
    };
    refreshMapSprite();
    const topAssetBar = el(
      "div",
      { style: "display: flex; flex-direction: row; gap: 12px; align-items: center; flex-wrap: wrap;" },
      el(
        "div",
        { class: "showcase-col", style: "align-items: center; gap: 4px;" },
        el("div", { class: "fe-asset-stage-box", style: "min-width: 80px; min-height: 72px; display: grid; place-items: center;" }, mapSpriteImg),
        el("span", { class: "fe-script-note" }, `Map Sprite #${cls.spriteId}`),
      ),
      cardPortrait,
      changeSpriteBtn,
    );

    // --- Interactive Animation Stage (Map Idle, 4-Way Walk, Map Attack, Battle Stand/Attack/Crit) ---
    if (view.animIndex >= cls.battleAnims.length) view.animIndex = 0;
    const activeBattleAnim = cls.battleAnims[view.animIndex] ?? null;
    const stageHost = el("div", {
      class: "fe-asset-stage-box",
      style: "min-width: 320px; min-height: 224px; display: grid; place-items: center; overflow: auto; position: relative;",
    });
    const stageCaption = el("div", { class: "fe-script-note" }, "");
    // Preview-only controls, boxed next to the stage; shown for attack and crit.
    const hitControlsHost = el("div", {
      style: "display: none; padding: 8px 10px; background: var(--fe-navy-950); border: 2px solid var(--fe-navy-600);",
    });
    const token = ++loadToken;
    let stagePreviewData: BattleAnimFrames | null = null;
    let scrubStage: ((idx: number) => void) | null = null;
    let activeReel: FrameReelHandle | null = null;
    let refreshReel: (() => void) | null = null;
    let reelSelected = 0;
    let reelScrollLeft = 0;

    const mountStage = () => {
      hitControlsHost.style.display = "none";
      hitControlsHost.replaceChildren();
      if (view.animMode === "map-idle") {
        // Authentic FE8 standing map sprite timing (60fps ticks): frame 0 (32), frame 1 (4), frame 2 (32), frame 1 (4).
        const steps: Array<[number, number]> = [
          [0, 533],
          [1, 67],
          [2, 533],
          [1, 67],
        ];
        let step = 0;
        const stagePx = Math.round(32 * view.stageScale);
        const img = el("img", {
          src: assetUrl.mapSprite(cls.spriteId, view.faction, slug, spriteBust || undefined, 0),
          alt: cls.name,
          style: `zoom: ${view.stageScale}; image-rendering: pixelated; display: block;`,
        });
        stageHost.replaceChildren(el("div", { class: "fe-sprite-stage", style: `width: ${stagePx}px; height: ${stagePx}px;` }, img));
        stageCaption.textContent = `Standing Map Sprite #${cls.spriteId} (3-frame idle • ${view.stageScale}×)`;
        if (view.playing) {
          const schedule = () => {
            animTimer = window.setTimeout(() => {
              if (!root.isConnected || token !== loadToken) return stopAnim();
              step = (step + 1) % steps.length;
              img.src = assetUrl.mapSprite(cls.spriteId, view.faction, slug, spriteBust || undefined, steps[step][0]);
              schedule();
            }, steps[step][1]);
          };
          schedule();
        }
        return;
      }

      if (view.animMode.startsWith("walk-") || view.animMode === "map-selected") {
        const drawSize = Math.round(32 * view.stageScale);
        const canvasW = Math.max(160, drawSize + 32);
        const canvasH = Math.max(112, drawSize + 32);
        const canvas = el("canvas", {
          width: String(canvasW),
          height: String(canvasH),
          style: `width: ${canvasW}px; height: ${canvasH}px; image-rendering: pixelated; display: block;`,
        }) as HTMLCanvasElement;
        const ctx = canvas.getContext("2d")!;
        ctx.imageSmoothingEnabled = false;
        stageHost.replaceChildren(canvas);
        const strip = new Image();
        strip.src = assetUrl.movingSpriteStrip(cls.id, view.faction, slug, spriteBust || undefined);
        const dirMap: Record<string, { steps: Array<[number, number]>; flip: boolean; label: string }> = {
          "map-selected": {
            steps: [[12, 333], [13, 67], [14, 333], [13, 67]],
            flip: false,
            label: `Moving Map Sprite — Hovered / Selected (frames 12–14 • ${view.stageScale}×)`,
          },
          "walk-left": { steps: [[0, 133], [1, 133], [2, 133], [3, 133]], flip: false, label: `Moving Map Sprite — Walk Left (${view.stageScale}×)` },
          "walk-right": { steps: [[0, 133], [1, 133], [2, 133], [3, 133]], flip: true, label: `Moving Map Sprite — Walk Right (${view.stageScale}×)` },
          "walk-down": { steps: [[4, 133], [5, 133], [6, 133], [7, 133]], flip: false, label: `Moving Map Sprite — Walk Down (${view.stageScale}×)` },
          "walk-up": { steps: [[8, 133], [9, 133], [10, 133], [11, 133]], flip: false, label: `Moving Map Sprite — Walk Up (${view.stageScale}×)` },
        };
        const cfg = dirMap[view.animMode];
        stageCaption.textContent = cfg.label;

        const drawFrame = (frameIdx: number) => {
          ctx.clearRect(0, 0, canvas.width, canvas.height);
          const count = Math.max(1, Math.floor(strip.naturalWidth / 32));
          const safeIdx = Math.min(frameIdx, count - 1);
          const dx = Math.round((canvas.width - drawSize) / 2);
          const dy = Math.round((canvas.height - drawSize) / 2);
          ctx.save();
          if (cfg.flip) {
            ctx.translate(dx + drawSize, dy);
            ctx.scale(-1, 1);
            ctx.drawImage(strip, safeIdx * 32, 0, 32, 32, 0, 0, drawSize, drawSize);
          } else {
            ctx.drawImage(strip, safeIdx * 32, 0, 32, 32, dx, dy, drawSize, drawSize);
          }
          ctx.restore();
        };

        strip.onload = () => {
          if (token !== loadToken) return;
          let step = 0;
          drawFrame(cfg.steps[0][0]);
          if (view.playing) {
            const schedule = () => {
              animTimer = window.setTimeout(() => {
                if (!root.isConnected || token !== loadToken) return stopAnim();
                step = (step + 1) % cfg.steps.length;
                drawFrame(cfg.steps[step][0]);
                schedule();
              }, cfg.steps[step][1]);
            };
            schedule();
          }
        };
        strip.onerror = () => {
          if (token !== loadToken) return;
          stageHost.replaceChildren(el("div", { class: "fe-script-note" }, "No moving map sprite for this class."));
        };
        return;
      }

      // Battle animation modes: Stand (8), Regular Attack (0), Critical Attack (2)
      if (!activeBattleAnim) {
        stageHost.replaceChildren(el("div", { class: "fe-script-note" }, "No battle animations assigned to this class."));
        stageCaption.textContent = "";
        return;
      }
      const romMode = view.animMode === "battle-crit" ? 2 : view.animMode === "battle-attack" ? 0 : 8;
      const isCrit = view.animMode === "battle-crit";
      const isAttackMode = view.animMode === "battle-attack" || isCrit;
      const wLabel = activeBattleAnim.isWeaponType
        ? (WEAPON_TYPE_NAMES[activeBattleAnim.weaponType] ?? `Type ${activeBattleAnim.weaponType}`)
        : `Item #${activeBattleAnim.weaponType}`;
      stageHost.replaceChildren(el("div", { class: "fe-script-note" }, "Loading animation frames…"));
      stageCaption.textContent = `${wLabel} • ${activeBattleAnim.animName || `Anim #${activeBattleAnim.animId}`} (#${activeBattleAnim.animId})`;

      void api
        .getBattleAnimFrames(slug, activeBattleAnim.animId, view.faction, romMode)
        .then((data) => {
          if (!root.isConnected || token !== loadToken) return;
          const total = data.frames.length;
          const hitKey = `${activeBattleAnim.animId}:${romMode}`;
          const defaultHit = data.hitFrame ?? (isAttackMode && total > 1 ? Math.floor(total * 0.55) : -1);
          const defaultPause = isCrit ? 36 : 26; // ~600ms crit hitstop, ~433ms regular hitstop (60fps ticks)
          const cfg = view.hitOverrides[hitKey] ?? { frame: defaultHit, pauseTicks: defaultPause };

          const img = el("img", {
            src: data.images[data.frames[0]?.image ?? 0] ?? "",
            alt: activeBattleAnim.animName,
            width: String(Math.round(data.width * view.stageScale)),
            height: String(Math.round(data.height * view.stageScale)),
            style: "image-rendering: pixelated; display: block;",
          });
          const hitBadge = el(
            "span",
            {
              class: `fe-badge fe-badge--${isCrit ? "gold" : "enemy"}`,
              style: "position: absolute; top: 8px; right: 8px; display: none;",
            },
            isCrit ? "CRIT HIT!" : "HIT!",
          );
          stageHost.replaceChildren(img, hitBadge);
          stageCaption.textContent = `${wLabel} • ${activeBattleAnim.animName || `Anim #${activeBattleAnim.animId}`} (${total} frame${total === 1 ? "" : "s"})`;
          stagePreviewData = data;
          scrubStage = (idx: number) => {
            view.playing = false;
            stopAnim();
            const clamped = Math.max(0, Math.min(total - 1, idx));
            img.src = data.images[data.frames[clamped]?.image ?? 0] ?? "";
            const isHit = isAttackMode && clamped === cfg.frame && cfg.pauseTicks > 0;
            hitBadge.style.display = isHit ? "inline-block" : "none";
            activeReel?.setPlayhead(clamped);
          };
          refreshReel?.();

          if (isAttackMode && total > 1) {
            const hitFrameInput = el("input", {
              class: "fe-input",
              type: "number",
              min: "0",
              max: String(total - 1),
              style: "width: 68px;",
            });
            hitFrameInput.value = String(cfg.frame >= 0 ? cfg.frame : 0);
            const hitPauseInput = el("input", {
              class: "fe-input",
              type: "number",
              min: "0",
              max: "120",
              style: "width: 68px;",
            });
            hitPauseInput.value = String(cfg.pauseTicks);

            const commitHit = () => {
              const f = Math.max(0, Math.min(total - 1, Math.round(Number(hitFrameInput.value)) || 0));
              const p = Math.max(0, Math.min(120, Math.round(Number(hitPauseInput.value)) || 0));
              view.hitOverrides[hitKey] = { frame: f, pauseTicks: p };
              cfg.frame = f;
              cfg.pauseTicks = p;
            };
            hitFrameInput.addEventListener("change", commitHit);
            hitPauseInput.addEventListener("change", commitHit);

            hitControlsHost.style.display = "block";
            hitControlsHost.replaceChildren(
              el("div", { class: "fe-label" }, "Hit Preview (preview only, not saved)"),
              row(
                el("span", { class: "fe-script-note" }, "Hit Frame:"),
                hitFrameInput,
                el("span", { class: "fe-script-note" }, `/ ${total - 1} • Hit Pause (ticks):`),
                hitPauseInput,
                feButton("Preview Hit", {
                  onClick: () => {
                    view.playing = false;
                    stopAnim();
                    const idx = Math.max(0, Math.min(total - 1, cfg.frame));
                    img.src = data.images[data.frames[idx].image];
                    hitBadge.style.display = "inline-block";
                  },
                }),
              ),
            );
          }

          if (!view.playing || total <= 1) return;

          let frameIdx = 0;
          let lastTime = performance.now();
          let elapsedTicks = 0;
          const tick = (now: number) => {
            if (!root.isConnected || token !== loadToken) return stopAnim();
            const dtMs = Math.max(0, Math.min(100, now - lastTime));
            elapsedTicks += (dtMs * 60) / 1000;
            lastTime = now;
            const isHit = isAttackMode && frameIdx === cfg.frame && cfg.pauseTicks > 0;
            const endPause = isAttackMode && frameIdx === total - 1 ? 20 : 0;
            const dur = Math.max(1, data.frames[frameIdx].duration) + (isHit ? cfg.pauseTicks : 0) + endPause;
            hitBadge.style.display = isHit ? "inline-block" : "none";
            if (elapsedTicks >= dur) {
              elapsedTicks -= dur;
              frameIdx = (frameIdx + 1) % total;
              img.src = data.images[data.frames[frameIdx].image];
              activeReel?.setPlayhead(frameIdx);
            }
            animRaf = window.requestAnimationFrame(tick);
          };
          animRaf = window.requestAnimationFrame(tick);
        })
        .catch((err) => {
          if (token !== loadToken) return;
          stageHost.replaceChildren(el("div", { class: "fe-script-note" }, `Could not load battle animation: ${err instanceof Error ? err.message : err}`));
        });
    };

    // --- Timing editor (inline) and the Aseprite export buttons (bottom bar) ---
    const timingHost = el("div", {});
    const banimButtons = el("div", { style: "display: contents;" });
    const banimNotes = el("div", { class: "showcase-col", style: "gap: 4px;" });
    const openSheet = async (file: string, editor: "aseprite" | "paintdotnet", note = "") => {
      const opened = await api.openAssetInAseprite(slug, file, editor);
      const pal = opened.palette ? ` (palette "${opened.palette}" synced)` : "";
      showToast(`Opened ${file} in ${opened.editor}${pal} — Ctrl+S then Reload Preview!` + note, "success");
    };
    const renderBanimTools = async () => {
      if (!activeBattleAnim) return;
      const animId = activeBattleAnim.animId;
      const { anims } = await api.listBattleAnims(slug);
      const custom = anims.find((a) => a.id === animId);
      const editSheet = (title: string, mode: string, editor: "aseprite" | "paintdotnet") =>
        feEditorIconButton(editor, title, () =>
          void api
            .exportBattleAnim(slug, animId, mode)
            .then(async (res) => {
              const back = res.sheets[`${mode}_back`];
              const note = !Object.keys(res.sheets).length
                ? " (older export: all modes share sheet.png)"
                : back
                  ? ` Effects drawn behind the fighter are in ${back}.`
                  : "";
              await openSheet(res.file, editor, note);
              renderDetail();
            })
            .catch(fail),
        );
      banimButtons.replaceChildren(
        el("span", { class: "fe-script-note" }, "Attack:"),
        editSheet("Export / Edit Attack in Aseprite", "melee_attack", "aseprite"),
        editSheet("Export / Edit Attack in Paint.NET", "melee_attack", "paintdotnet"),
        el("span", { class: "fe-script-note" }, "Crit:"),
        editSheet("Export / Edit Crit in Aseprite", "melee_crit", "aseprite"),
        editSheet("Export / Edit Crit in Paint.NET", "melee_crit", "paintdotnet"),
        feButton("New Battle Anim", {
          onClick: () =>
            void api
              .newBattleAnim(slug, custom ? custom.sourceAnimId : animId)
              .then((res) => {
                showToast(`Created battle anim #${res.id} and assigned it to ${cls.name}`, "success");
                savePatch(cls.id, { battleAnims: { [String(view.animIndex)]: res.id } });
              })
              .catch(fail),
        }),
      );
      banimNotes.replaceChildren(
        el("div", { class: "fe-script-note" }, custom ? `Editing battle_anims/${animId}/` : `Battle anim #${animId} (vanilla)`),
        el(
          "div",
          { class: "fe-script-note" },
          "Exported sheets: 248×160 px per frame (16-color indexed PNG, ground origin 140, 88)",
        ),
      );
      if (!custom || !view.animMode.startsWith("battle-")) return;
      const modeName =
        view.animMode === "battle-crit" ? "melee_crit" : view.animMode === "battle-attack" ? "melee_attack" : "stand";
      let timing = custom.modes[modeName];
      if (!timing || !timing.frames.length) return;
      const maxCell = Math.max(
        0,
        ...Object.values(custom.modes).flatMap((m) => m.frames.map((f) => f.frame)),
      );
      const drawReel = () => {
        if (!timing || !timing.frames.length) return;
        const handle = createFrameReel({
          modeName,
          frames: timing.frames,
          strikeFrame: timing.strikeFrame,
          maxCell,
          preview: stagePreviewData,
          selectedIndex: reelSelected,
          scrollLeft: reelScrollLeft,
          onSelect: (idx) => {
            reelSelected = idx;
            drawReel();
            scrubStage?.(idx);
          },
          onScroll: (left) => {
            reelScrollLeft = left;
          },
          onSave: (body, nextSelected) => {
            reelSelected = nextSelected;
            void api
              .putBattleAnim(slug, animId, { mode: modeName, ...body })
              .then((updated) => {
                delete view.hitOverrides[`${animId}:0`];
                delete view.hitOverrides[`${animId}:2`];
                timing = updated.modes[modeName];
                stagePreviewData = null;
                drawReel();
                mountStage();
              })
              .catch(fail);
          },
        });
        activeReel = handle;
        timingHost.replaceChildren(handle.element);
      };
      refreshReel = drawReel;
      drawReel();
    };
    void renderBanimTools().catch(fail);

    const editSprite = (exported: Promise<{ file: string }>, editor: "aseprite" | "paintdotnet", size = "") =>
      void exported
        .then(async (res) => {
          spriteBust = Date.now();
          await openSheet(res.file, editor, size);
          refreshMapSprite();
          mountStage();
        })
        .catch(fail);
    const asepriteBar = row(
      el("span", { class: "fe-script-note" }, "Standing:"),
      feEditorIconButton("aseprite", "Edit Standing in Aseprite", () =>
        editSprite(api.exportStandingSprite(slug, cls.spriteId), "aseprite"),
      ),
      feEditorIconButton("paintdotnet", "Edit Standing in Paint.NET", () =>
        editSprite(api.exportStandingSprite(slug, cls.spriteId), "paintdotnet"),
      ),
      el("span", { class: "fe-script-note" }, "Moving:"),
      feEditorIconButton("aseprite", "Edit Moving in Aseprite", () =>
        editSprite(api.exportMovingSprite(slug, cls.id), "aseprite", " (480×32 strip)"),
      ),
      feEditorIconButton("paintdotnet", "Edit Moving in Paint.NET", () =>
        editSprite(api.exportMovingSprite(slug, cls.id), "paintdotnet", " (480×32 strip)"),
      ),
      banimButtons,
      feButton("Reload Preview", {
        variant: "saphryn",
        onClick: () => {
          spriteBust = Date.now();
          renderDetail();
          showToast("Reloaded sprites from disk");
        },
      }),
    );
    asepriteBar.style.flexWrap = "wrap";

    const weaponTabs = cls.battleAnims.length > 1
      ? row(
          el("span", { class: "fe-script-note" }, "Weapon:"),
          ...cls.battleAnims.map((ba, idx) => {
            const wLabel = ba.isWeaponType ? (WEAPON_TYPE_NAMES[ba.weaponType] ?? `Type ${ba.weaponType}`) : `Item #${ba.weaponType}`;
            return feButton(`${wLabel} (${ba.animName || `#${ba.animId}`})`, {
              active: view.animIndex === idx,
              onClick: () => {
                view.animIndex = idx;
                renderDetail();
              },
            });
          }),
        )
      : null;

    const modeButtons = el(
      "div",
      { class: "showcase-col", style: "gap: 4px; width: 156px; flex-shrink: 0;" },
      ...ANIM_MODES.map(([mode, label]) => {
        const btn = feButton(label, {
          variant: mode.startsWith("battle-") ? "gold" : "default",
          active: view.animMode === mode,
          onClick: () => {
            view.animMode = mode;
            renderDetail();
          },
        });
        btn.style.width = "100%";
        return btn;
      }),
    );
    if (weaponTabs) weaponTabs.style.cssText += "flex-wrap: wrap; justify-content: center;";

    mountStage();

    // --- Identity & Promotion fields ---
    const nameInput = el("input", { class: "fe-input", maxlength: "24" });
    nameInput.value = cls.name;
    nameInput.addEventListener("change", () => {
      if (nameInput.value.trim()) savePatch(cls.id, { name: nameInput.value.trim() });
    });

    const descInput = el("textarea", { class: "fe-textarea", rows: "2", maxlength: "120" });
    descInput.value = cls.description;
    descInput.addEventListener("change", () => savePatch(cls.id, { description: descInput.value.trim() }));

    const promoCls = catalog.classes.find((c) => c.id === cls.promotion);
    const promoRow = row(
      el(
        "span",
        { class: "fe-class-pill" },
        promoCls ? el("img", { src: assetUrl.mapSprite(promoCls.spriteId, view.faction, slug), alt: "", style: "image-rendering: pixelated; max-height: 28px;" }) : el("span", {}),
        el("strong", {}, promoCls ? promoCls.name : "(None)"),
        el("span", { class: "fe-script-note" }, `#${cls.promotion}`),
      ),
      feButton("Change Promotion…", {
        onClick: () =>
          showIconPickerModal({
            title: `Promotion Class for ${cls.name}`,
            options: classOptions(),
            value: String(cls.promotion),
            iconScale: 2,
            placeholder: "Search classes…",
            onSelect: (val) => savePatch(cls.id, { promotion: Number(val) }),
          }),
      }),
    );

    const slowCheck = el("input", { type: "checkbox" });
    slowCheck.checked = Boolean(cls.slowWalking);
    slowCheck.addEventListener("change", () => savePatch(cls.id, { slowWalking: slowCheck.checked ? 1 : 0 }));

    const footprintSelect = (axis: 0 | 1) => {
      const current = cls.footprint ?? [1, 1];
      const sel = el("select", { class: "fe-select" }, ...[1, 2, 3].map((n) => el("option", { value: String(n) }, `${n}`)));
      sel.value = String(current[axis]);
      sel.addEventListener("change", () => {
        const next: [number, number] = [current[0], current[1]];
        next[axis] = Number(sel.value);
        savePatch(cls.id, { footprint: next });
      });
      return field(axis === 0 ? "Footprint Width" : "Footprint Height", sel);
    };

    const attrRow = el(
      "div",
      { class: "showcase-row", style: "gap: 10px; flex-wrap: wrap;" },
      ...CLASS_ATTRIBUTES.map(([bit, label]) => {
        const chk = el("input", { type: "checkbox" });
        chk.checked = Boolean(cls.attributes & bit);
        chk.addEventListener("change", () => {
          const next = chk.checked ? (cls.attributes | bit) >>> 0 : (cls.attributes & ~bit) >>> 0;
          savePatch(cls.id, { attributes: next });
        });
        return el("label", { class: "fe-check-row" }, chk, label);
      }),
    );

    // --- Stat Grids ---
    const statInputs = <T extends Record<string, number>>(
      keys: readonly (keyof T & string)[],
      values: T,
      min: number,
      max: number,
      onCommit: (next: T) => void,
    ) =>
      el(
        "div",
        { style: `display: grid; grid-template-columns: repeat(${Math.min(keys.length, 8)}, minmax(0, 1fr)); gap: 6px;` },
        ...keys.map((k) => {
          const inp = el("input", { class: "fe-input", type: "number", min: String(min), max: String(max) });
          inp.value = String(values[k]);
          inp.addEventListener("change", () => {
            const val = Math.max(min, Math.min(max, Math.round(Number(inp.value)) || 0));
            onCommit({ ...values, [k]: val });
          });
          return field(k.toUpperCase(), inp);
        }),
      );

    const rankGrid = el(
      "div",
      { style: "display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 8px;" },
      ...WEAPON_RANK_NAMES.map((label, idx) => {
        const currentVal = cls.weaponRanks[idx] ?? 0;
        const opts = [...RANK_OPTIONS];
        if (!opts.some(([v]) => v === currentVal)) opts.push([currentVal, `${currentVal} WExp`]);
        const sel = el(
          "select",
          { class: "fe-select" },
          ...opts.map(([val, text]) => el("option", { value: String(val) }, text)),
        );
        sel.value = String(currentVal);
        sel.addEventListener("change", () => {
          const next = [...cls.weaponRanks];
          next[idx] = Number(sel.value);
          savePatch(cls.id, { weaponRanks: next });
        });
        return field(label, sel);
      }),
    );

    const resetBtn =
      cls.status === "edited"
        ? feButton("Reset to Vanilla", {
            variant: "danger",
            onClick: () =>
              showConfirmModal(
                `Reset "${cls.name}" to Vanilla?`,
                [el("p", {}, `Restore class #${cls.id} (${hex(cls.id)}) to its vanilla FE8 record?`)],
                {
                  onOkay: () => {
                    void api
                      .deleteClass(slug, cls.id)
                      .then(async () => {
                        catalog = await api.getClassCatalog(slug);
                        showToast(`Reset class #${cls.id}`, "success");
                        renderList(true);
                        renderDetail();
                      })
                      .catch(fail);
                  },
                },
              ),
          })
        : null;

    detailHost.replaceChildren(
      el(
        "div",
        { class: "showcase-col", style: "gap: 12px;" },
        feWindow(`Class #${cls.id} (${hex(cls.id)}) — Sprites & Animations`, [
          el(
            "div",
            { class: "showcase-col", style: "gap: 10px;" },
            row(
              el("strong", { style: "font-size: 16px;" }, cls.name),
              feBadge(cls.status.toUpperCase(), cls.status === "edited" ? "gold" : "flag"),
              ...FACTIONS.map((f) =>
                feButton(f.toUpperCase(), {
                  variant: f === "player" ? "primary" : f === "enemy" ? "danger" : "success",
                  active: view.faction === f,
                  onClick: () => {
                    view.faction = f;
                    renderList(true);
                    renderDetail();
                  },
                }),
              ),
              feButton(view.playing ? "Pause" : "Play", {
                active: view.playing,
                onClick: () => {
                  view.playing = !view.playing;
                  renderDetail();
                },
              }),
              row(
                el("span", { class: "fe-script-note" }, "Scale:"),
                ...STAGE_SCALES.map((sc) =>
                  feButton(`${sc}×`, {
                    active: view.stageScale === sc,
                    onClick: () => {
                      view.stageScale = sc;
                      renderDetail();
                    },
                  }),
                ),
              ),
              resetBtn,
            ),
            topAssetBar,
            el(
              "div",
              { style: "display: flex; flex-direction: row; flex-wrap: wrap; gap: 14px; align-items: flex-start;" },
              modeButtons,
              el(
                "div",
                { class: "showcase-col", style: "align-items: center; gap: 8px; flex: 1 1 340px; min-width: 0;" },
                stageHost,
                stageCaption,
                weaponTabs,
                hitControlsHost,
              ),
            ),
            timingHost,
            banimNotes,
            asepriteBar,
          ),
        ]),
        feWindow("Identity, Promotion & Attributes", [
          el(
            "div",
            { class: "showcase-col", style: "gap: 10px;" },
            row(
              field("Class Name", nameInput),
              field("Promotes To", promoRow),
              el("label", { class: "fe-check-row", style: "margin-top: 16px;" }, slowCheck, "Slow Walking"),
            ),
            row(footprintSelect(0), footprintSelect(1)),
            field("Description", descInput),
            el("div", { class: "fe-label" }, "Class Attributes"),
            attrRow,
          ),
        ]),
        feWindow("Stats, Caps, Growths & Weapon Ranks", [
          el(
            "div",
            { class: "showcase-col", style: "gap: 10px;" },
            el("div", { class: "fe-label" }, "Class Base Stats"),
            statInputs(BASE_KEYS, cls.baseStats, 0, 60, (next) => savePatch(cls.id, { baseStats: next })),
            el("div", { class: "fe-label" }, "Stat Caps"),
            statInputs(MAX_KEYS, cls.maxStats, 0, 80, (next) => savePatch(cls.id, { maxStats: next })),
            el("div", { class: "fe-label" }, "Class Growths (%) — used for generic enemies"),
            statInputs(GROWTH_KEYS, cls.growths, 0, 255, (next) => savePatch(cls.id, { growths: next })),
            el("div", { class: "fe-label" }, "Promotion Gains"),
            statInputs(PROMO_KEYS, cls.promoGains, -20, 30, (next) => savePatch(cls.id, { promoGains: next })),
            el("div", { class: "fe-label" }, "Base Weapon Ranks"),
            rankGrid,
          ),
        ]),
      ),
    );
  };

  const renderList = (keepScroll = false) => {
    persist();
    const prevScrollEl = listHost.querySelector<HTMLElement>(".fe-class-list");
    if (prevScrollEl) listScrollTop = prevScrollEl.scrollTop;

    const q = view.query.trim().toLowerCase();
    const filtered = catalog.classes.filter((c) => {
      if (view.filter === "edited" && c.status !== "edited") return false;
      if (!q) return true;
      return c.name.toLowerCase().includes(q) || String(c.id).includes(q);
    });

    const search = el("input", { class: "fe-input", placeholder: "Search class name or ID…" });
    search.value = view.query;
    search.addEventListener("input", () => {
      view.query = search.value;
      renderList();
    });

    const filterTabs = el(
      "div",
      { class: "fe-tabs" },
      ...(["all", "edited"] as Filter[]).map((f) =>
        el(
          "button",
          {
            type: "button",
            class: view.filter === f ? "fe-tab is-active" : "fe-tab",
            onClick: () => {
              view.filter = f;
              renderList();
            },
          },
          `${f.toUpperCase()} (${catalog.classes.filter((c) => f === "all" || c.status === "edited").length})`,
        ),
      ),
    );

    cards.clear();
    const list = el(
      "div",
      { class: "fe-class-list", style: "max-height: 64vh; overflow: auto; display: flex; flex-direction: column; gap: 4px;" },
      ...filtered.map((c) => {
        const card = el(
          "button",
          {
            type: "button",
            class: `fe-unit-card${c.id === view.selected ? " is-selected" : ""}`,
            style: "text-align: left; width: 100%; color: var(--fe-text-light); font-family: var(--fe-font-ui); grid-template-columns: 64px 1fr auto;",
            onClick: () => {
              cards.get(view.selected)?.classList.remove("is-selected");
              view.selected = c.id;
              card.classList.add("is-selected");
              renderDetail();
            },
          },
          el(
            "div",
            { class: "fe-sprite-stage", style: "width: 64px; min-height: 32px;" },
            el("img", {
              src: assetUrl.mapSprite(c.spriteId, view.faction, slug),
              alt: "",
              loading: "lazy",
              style: "zoom: 2; image-rendering: pixelated; display: block;",
            }),
          ),
          el(
            "div",
            { style: "min-width: 0;" },
            el("div", { style: "font-size: 15px; font-weight: 600; color: var(--fe-text-light); white-space: nowrap; overflow: hidden; text-overflow: ellipsis;" }, c.name),
            el("div", { class: "fe-script-note" }, `#${c.id} • ${c.battleAnims.length} battle anim${c.battleAnims.length === 1 ? "" : "s"}`),
          ),
          c.status === "edited" ? feBadge("EDITED", "gold") : el("span", {}),
        );
        cards.set(c.id, card);
        return card;
      }),
    );

    listHost.replaceChildren(search, filterTabs, list);
    if (keepScroll) list.scrollTop = listScrollTop;
    list.addEventListener("scroll", () => {
      listScrollTop = list.scrollTop;
    });
  };

  root.replaceChildren(
    el(
      "div",
      { style: "display: grid; grid-template-columns: 320px minmax(0, 1fr); gap: 14px; align-items: start;" },
      feWindow("Classes", [listHost]),
      detailHost,
    ),
  );
  renderList();
  renderDetail();
}
