/**
 * Portraits & Sprites Manager: browse all vanilla + custom FE8 portraits,
 * standing map sprites and item icons, and import custom PNGs (auto-quantized to
 * 16-color GBA format and packed into MyHack.gba on build).
 */
import { api, assetUrl, EffectDoc, EffectList, IconAsset, IconList, PortraitAsset, ProjectAssets, SpriteAsset } from "../api";
import { el, feBadge, feButton, feWindow, showConfirmModal, showModal, showToast } from "../ui/components";
import { loadViewState, saveViewState } from "../ui/persist";

const SIZE_LABELS = ["16×16", "16×32", "32×32", "48×48", "64×64"];
const SPRITE_DIMS: readonly [number, number][] = [
  [16, 16],
  [16, 32],
  [32, 32],
  [48, 48],
  [64, 64],
];
const SPRITE_SCALES = [1, 1.5, 2, 3, 4] as const;
const FACTIONS = ["player", "enemy", "npc"] as const;

const message = (error: unknown) => (error instanceof Error ? error.message : String(error));

function readFileBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error("Could not read file"));
    reader.onload = () => resolve(String(reader.result ?? ""));
    reader.readAsDataURL(file);
  });
}

/** Ask for a PNG file and hand over its data URL. */
function pickPng(onPick: (dataUrl: string) => void): void {
  const input = el("input", { type: "file", accept: "image/png" });
  input.addEventListener("change", () => {
    const file = input.files?.[0];
    if (file) void readFileBase64(file).then(onPick, (err) => showToast(message(err), "danger"));
  });
  input.click();
}

const STANDING_STEPS: ReadonlyArray<[number, number]> = [
  [0, 533],
  [1, 67],
  [2, 533],
  [1, 67],
];
/** The 15 moving frames: [label, [frame, ms] steps, mirrored]. */
const MOVING_ANIMS: ReadonlyArray<[string, ReadonlyArray<[number, number]>, boolean]> = [
  ["Walk Left", [[0, 133], [1, 133], [2, 133], [3, 133]], false],
  ["Walk Right", [[0, 133], [1, 133], [2, 133], [3, 133]], true],
  ["Walk Down", [[4, 133], [5, 133], [6, 133], [7, 133]], false],
  ["Walk Up", [[8, 133], [9, 133], [10, 133], [11, 133]], false],
  ["Selected", [[12, 333], [13, 67], [14, 333], [13, 67]], false],
];

/** A looping canvas over a frame strip (vertical or horizontal); stops once removed from the page. */
function animatedStrip(
  url: string,
  width: number,
  height: number,
  steps: ReadonlyArray<[number, number]>,
  opts: { vertical?: boolean; flip?: boolean; scale?: number } = {},
): HTMLCanvasElement {
  const scale = opts.scale ?? 3;
  const canvas = el("canvas", {
    width: String(width),
    height: String(height),
    style: `width: ${width * scale}px; height: ${height * scale}px; image-rendering: pixelated; display: block;`,
  }) as HTMLCanvasElement;
  const strip = new Image();
  strip.onload = () => {
    let step = 0;
    let shown = false;
    const tick = () => {
      if (shown && !canvas.isConnected) return;
      shown = canvas.isConnected;
      const [frame, ms] = steps[step];
      const ctx = canvas.getContext("2d")!;
      ctx.setTransform(opts.flip ? -1 : 1, 0, 0, 1, opts.flip ? width : 0, 0);
      ctx.clearRect(0, 0, width, height);
      const x = opts.vertical ? 0 : frame * width;
      const y = opts.vertical ? frame * height : 0;
      ctx.drawImage(strip, x, y, width, height, 0, 0, width, height);
      step = (step + 1) % steps.length;
      window.setTimeout(tick, ms);
    };
    tick();
  };
  strip.src = url;
  return canvas;
}

function statusBadge(status: "vanilla" | "edited" | "new"): HTMLElement {
  if (status === "new") return feBadge("NEW", "npc");
  if (status === "edited") return feBadge("EDITED", "gold");
  return feBadge("VANILLA", "flag");
}

export function renderAssets(slug: string | null, ready: Promise<unknown>): HTMLElement {
  const root = el(
    "div",
    { style: "padding: 14px;" },
    feWindow("Portraits & Sprites", [el("div", {}, slug ? "Loading…" : "Open a project in Project Select first.")]),
  );
  if (!slug) return root;
  void (async () => {
    await ready;
    const data = await api.getAssets(slug);
    if (!root.isConnected) return;
    mount(root, slug, data);
  })().catch((error) => {
    root.replaceChildren(feWindow("Portraits & Sprites", [el("div", {}, `Could not load assets: ${message(error)}`)]));
  });
  return root;
}

function mount(root: HTMLElement, slug: string, initial: ProjectAssets): void {
  let assets = initial;
  const saved = loadViewState(slug, "assets", {
    tab: "portraits" as "portraits" | "sprites" | "effects" | "icons",
    selectedIcon: 0 as number | null,
    selectedEffect: null as string | null,
    query: "",
    customOnly: false,
    faction: "player" as (typeof FACTIONS)[number],
    spriteScale: 2,
    selectedPortrait: assets.portraits[0]?.id ?? (null as number | null),
    selectedSprite: assets.sprites[0]?.id ?? (null as number | null),
  });
  let tab: "portraits" | "sprites" | "effects" | "icons" = saved.tab;
  let selectedIcon: number | null = saved.selectedIcon;
  let iconScrollTop = 0;
  let selectedEffect: string | null = saved.selectedEffect;
  let query = saved.query;
  let customOnly = saved.customOnly;
  let faction: (typeof FACTIONS)[number] = saved.faction;
  let spriteScale: number = saved.spriteScale;
  let selectedPortrait: number | null = saved.selectedPortrait;
  let selectedSprite: number | null = saved.selectedSprite;
  let portraitScrollTop = 0;
  let spriteScrollTop = 0;
  let rev = Date.now();
  const persist = () =>
    saveViewState(slug, "assets", { tab, query, customOnly, faction, spriteScale, selectedPortrait, selectedSprite, selectedEffect, selectedIcon });

  const tabsHost = el("div", { class: "fe-tabs", style: "margin-bottom: 12px;" });
  const contentHost = el("div", {});

  const reload = async (pickPortrait?: number, pickSprite?: number) => {
    assets = await api.getAssets(slug);
    rev = Date.now();
    if (pickPortrait !== undefined) selectedPortrait = pickPortrait;
    if (pickSprite !== undefined) selectedSprite = pickSprite;
    render();
  };

  const openImportPortraitModal = (override?: PortraitAsset) => {
    const nameInput = el("input", { class: "fe-input", maxlength: "48", placeholder: "e.g. Aeloria" });
    nameInput.value = override ? override.name : "";
    const idInput = el("input", { class: "fe-input", type: "number", min: "1", max: "510" });
    idInput.value = String(override ? override.id : (assets.nextPortraitId ?? 257));
    const registerCheck = el("input", { type: "checkbox" });
    registerCheck.checked = !override;
    const fileInput = el("input", { type: "file", accept: "image/png" });
    const previewBox = el("div", { class: "fe-asset-upload-preview" }, "Choose a PNG (any size, 80×72, or 128×112 FE8 hackbox)");
    let pngBase64 = "";

    fileInput.addEventListener("change", () => {
      const file = fileInput.files?.[0];
      if (!file) return;
      if (!nameInput.value.trim()) nameInput.value = file.name.replace(/\.png$/i, "");
      void readFileBase64(file).then((dataUrl) => {
        pngBase64 = dataUrl;
        previewBox.replaceChildren(el("img", { src: dataUrl, alt: "preview", class: "fe-asset-preview-img" }));
      });
    });

    showConfirmModal(
      override ? `Replace Portrait #${override.id}` : "Import New Portrait",
      [
        el("div", { class: "showcase-col", style: "gap: 10px;" },
          el("label", { class: "fe-field" }, el("span", { class: "fe-label" }, "Name"), nameInput),
          el("label", { class: "fe-field" }, el("span", { class: "fe-label" }, "Portrait ID (1–510)"), idInput),
          el("label", { class: "fe-field" }, el("span", { class: "fe-label" }, "PNG Image"), fileInput),
          previewBox,
          el("label", { class: "fe-check-row" }, registerCheck, "Also register as RPGScript speaker (units.json)"),
          el("div", { class: "fe-script-note" }, "Auto-quantizes to 16-color GBA palette and slices 80×72 mug + 32×32 mini-mug."),
        ),
      ],
      {
        onOkay: () => {
          if (!pngBase64) {
            showToast("Choose a PNG file first", "danger");
            return;
          }
          const id = Number(idInput.value);
          void api
            .importPortrait(slug, {
              name: nameInput.value.trim() || `Portrait ${id}`,
              id: Number.isInteger(id) && id >= 1 && id <= 510 && id !== 256 ? id : undefined,
              pngBase64,
              registerSpeaker: registerCheck.checked,
            })
            .then((created) => {
              showToast(
                created.speaker
                  ? `Imported portrait #${created.id} & speaker "${created.speaker}"`
                  : `Imported portrait #${created.id}`,
                "success",
              );
              return reload(created.id);
            })
            .catch((err) => showToast(message(err), "danger"));
        },
      },
    );
  };

  const openInEditor = async (file: string) => {
    const opened = await api.openAssetInAseprite(slug, file);
    showToast(
      opened.editor === "default"
        ? `Opened ${file} in default editor (set ASEPRITE_EXE for Aseprite)`
        : `Opened ${file} in ${opened.editor} — Ctrl+S then Reload Preview!`,
      "success",
    );
  };
  const attempt = (action: () => Promise<unknown>) => void action().catch((err) => showToast(message(err), "danger"));

  const openSpriteViewer = (spriteId: number, pickedClass?: number) => {
    const item = assets.sprites.find((s) => s.id === spriteId);
    if (!item) return;
    let classId = pickedClass ?? item.classIds[0];
    const body = el("div", { class: "showcase-col", style: "gap: 12px; max-height: 72vh; overflow: auto;" });
    const close = showModal(`Map Sprite #${item.id} — ${item.name}`, [body]);

    const draw = () => {
      const sprite = assets.sprites.find((s) => s.id === spriteId);
      if (!sprite) return close();
      const [w, h] = SPRITE_DIMS[sprite.size] ?? [16, 16];
      const labelled = (label: string, canvas: HTMLElement) =>
        el(
          "div",
          { class: "showcase-col", style: "align-items: center; gap: 4px;" },
          el("div", { class: "fe-asset-stage-box" }, canvas),
          el("span", { class: "fe-script-note" }, label),
        );
      const row = (...children: Array<HTMLElement | null>) =>
        el("div", { class: "showcase-row", style: "gap: 8px; flex-wrap: wrap; align-items: flex-end;" }, ...children);
      const movingHost = row();
      if (sprite.hasMoving) {
        const url = assetUrl.spriteMovingStrip(sprite.id, faction, slug, classId, rev);
        movingHost.append(
          ...MOVING_ANIMS.map(([label, steps, flip]) => labelled(label, animatedStrip(url, 32, 32, steps, { flip }))),
        );
      } else {
        movingHost.append(
          el("div", { class: "fe-script-note" }, "No class uses this sprite, so it has no moving sprite. Import a 480×32 PNG to add one."),
        );
      }
      const classSelect = el(
        "select",
        { class: "fe-select" },
        ...sprite.classIds.map((id) => el("option", { value: String(id) }, `Class #${id}`)),
      );
      classSelect.value = String(classId);
      classSelect.addEventListener("change", () => {
        classId = Number(classSelect.value);
        draw();
      });
      // Re-read the lists (and bust image caches) without leaving the viewer.
      const refresh = async () => {
        await reload();
        draw();
      };
      const importStanding = () =>
        pickPng((pngBase64) =>
          attempt(async () => {
            await api.importSprite(slug, { name: sprite.name, id: sprite.id, size: sprite.size, pngBase64 });
            showToast("Imported standing sprite", "success");
            await refresh();
          }),
        );
      const importMoving = () =>
        pickPng((pngBase64) =>
          attempt(async () => {
            await api.importSpriteMoving(slug, sprite.id, pngBase64, classId);
            showToast("Imported moving sprite", "success");
            await refresh();
          }),
        );
      const reset = sprite.status === "new" ? "Delete" : "Reset to Vanilla";

      body.replaceChildren(
        row(feBadge(SIZE_LABELS[sprite.size] ?? "16×16", "saphryn"), statusBadge(sprite.status)),
        row(
          ...FACTIONS.map((f) =>
            feButton(f.toUpperCase(), {
              variant: f === "player" ? "primary" : f === "enemy" ? "danger" : "success",
              active: faction === f,
              onClick: () => {
                faction = f;
                render();
                draw();
              },
            }),
          ),
          sprite.classIds.length > 1 ? classSelect : null,
        ),
        ...(sprite.size >= 3
          ? [el(
              "div",
              { class: "fe-script-note" },
              "Giant standing sprite: drawn over the unit's whole footprint on the map. While selected or moving, the unit shows its class's 32×32 moving sprite; menus show a shrunk copy.",
            )]
          : []),
        el("strong", {}, "Standing (3 frames)"),
        row(
          labelled(
            "Idle",
            animatedStrip(
              `${assetUrl.mapSprite(sprite.id, faction, slug, rev)}&strip=1`,
              w,
              h,
              STANDING_STEPS,
              { vertical: true, scale: 4 },
            ),
          ),
        ),
        el("strong", {}, "Moving (15 frames)"),
        movingHost,
        row(
          feButton("Edit Standing in Aseprite", {
            variant: "primary",
            onClick: () =>
              attempt(async () => {
                const res = await api.exportStandingSprite(slug, sprite.id);
                await openInEditor(res.file);
                await refresh();
              }),
          }),
          feButton("Edit Moving in Aseprite", {
            variant: "primary",
            disabled: !sprite.hasMoving,
            onClick: () =>
              attempt(async () => {
                const res = await api.exportSpriteMoving(slug, sprite.id, classId);
                await openInEditor(res.file);
                await refresh();
              }),
          }),
          feButton("Clone to New Sprite", {
            variant: "gold",
            onClick: () =>
              attempt(async () => {
                const created = await api.cloneSprite(slug, sprite.id, classId);
                showToast(`Cloned to map sprite #${created.id} (${created.file})`, "success");
                await reload(undefined, created.id);
                close();
                openSpriteViewer(created.id);
              }),
          }),
          feButton("Reload Preview", { variant: "saphryn", onClick: () => attempt(refresh) }),
        ),
        row(
          feButton("Import Standing PNG…", { onClick: importStanding }),
          feButton("Import Moving PNG…", { onClick: importMoving }),
          feButton("Export PNGs", {
            onClick: () =>
              attempt(async () => {
                const files = [(await api.exportStandingSprite(slug, sprite.id)).file];
                if (sprite.hasMoving) files.push((await api.exportSpriteMoving(slug, sprite.id, classId)).file);
                showToast(`Exported ${files.join(" and ")}`, "success");
                await refresh();
              }),
          }),
          sprite.status !== "vanilla" || sprite.movingEdited
            ? feButton(reset, {
                variant: "danger",
                onClick: () =>
                  showConfirmModal(
                    `${reset}?`,
                    [el("p", {}, `Remove the custom files of map sprite #${sprite.id} (${sprite.name})?`)],
                    {
                      onOkay: () =>
                        attempt(async () => {
                          await api.deleteSprite(slug, sprite.id);
                          showToast(`Removed custom map sprite #${sprite.id}`, "success");
                          await refresh();
                        }),
                    },
                  ),
              })
            : null,
        ),
        el(
          "div",
          { class: "fe-script-note" },
          "Exports are indexed PNGs: standing is a vertical 3-frame strip, moving a 480×32 strip of 15 frames.",
        ),
      );
    };
    draw();
  };

  const openImportSpriteModal = (override?: SpriteAsset) => {
    const nameInput = el("input", { class: "fe-input", maxlength: "48", placeholder: "e.g. Spellblade" });
    nameInput.value = override ? override.name : "";
    const idInput = el("input", { class: "fe-input", type: "number", min: "0", max: "127" });
    idInput.value = String(override ? override.id : (assets.nextSpriteId ?? 107));
    const sizeSelect = el(
      "select",
      { class: "fe-select" },
      el("option", { value: "" }, "Auto-detect from PNG"),
      el("option", { value: "0" }, "16×16 (Standard)"),
      el("option", { value: "1" }, "16×32 (Tall / Mounted)"),
      el("option", { value: "2" }, "32×32 (Large / Monster)"),
      el("option", { value: "3" }, "48×48 (Giant)"),
      el("option", { value: "4" }, "64×64 (Giant)"),
    );
    if (override) sizeSelect.value = String(override.size);
    const fileInput = el("input", { type: "file", accept: "image/png" });
    const previewBox = el("div", { class: "fe-asset-upload-preview" }, "Choose a PNG (16×16 up to 64×64, or a 3-frame vertical sheet)");
    let pngBase64 = "";

    fileInput.addEventListener("change", () => {
      const file = fileInput.files?.[0];
      if (!file) return;
      if (!nameInput.value.trim()) nameInput.value = file.name.replace(/\.png$/i, "");
      void readFileBase64(file).then((dataUrl) => {
        pngBase64 = dataUrl;
        previewBox.replaceChildren(el("img", { src: dataUrl, alt: "preview", class: "fe-asset-preview-img" }));
      });
    });

    showConfirmModal(
      override ? `Replace Map Sprite #${override.id}` : "Import New Map Sprite",
      [
        el("div", { class: "showcase-col", style: "gap: 10px;" },
          el("label", { class: "fe-field" }, el("span", { class: "fe-label" }, "Name"), nameInput),
          el("label", { class: "fe-field" }, el("span", { class: "fe-label" }, "Sprite ID (0–127)"), idInput),
          el("label", { class: "fe-field" }, el("span", { class: "fe-label" }, "Frame Size"), sizeSelect),
          el("label", { class: "fe-field" }, el("span", { class: "fe-label" }, "PNG Image"), fileInput),
          previewBox,
          el("div", { class: "fe-script-note" }, "Quantizes to FE8's map-sprite faction palette and packs 3 standing frames."),
        ),
      ],
      {
        onOkay: () => {
          if (!pngBase64) {
            showToast("Choose a PNG file first", "danger");
            return;
          }
          const id = Number(idInput.value);
          const size = sizeSelect.value === "" ? undefined : Number(sizeSelect.value);
          void api
            .importSprite(slug, {
              name: nameInput.value.trim() || `Sprite ${id}`,
              id: Number.isInteger(id) && id >= 0 && id <= 127 ? id : undefined,
              size,
              pngBase64,
            })
            .then((created) => {
              showToast(`Imported map sprite #${created.id}`, "success");
              return reload(undefined, created.id);
            })
            .catch((err) => showToast(message(err), "danger"));
        },
      },
    );
  };

  const openNewGiantSpriteModal = () => {
    const nameInput = el("input", { class: "fe-input", maxlength: "48", placeholder: "e.g. War Wagon" });
    const sizeSelect = el(
      "select",
      { class: "fe-select" },
      el("option", { value: "4" }, "64×64 (up to a 3×3 footprint)"),
      el("option", { value: "3" }, "48×48 (2×2 footprint)"),
    );
    showConfirmModal(
      "New Giant Sprite",
      [
        el("div", { class: "showcase-col", style: "gap: 10px;" },
          el("label", { class: "fe-field" }, el("span", { class: "fe-label" }, "Name"), nameInput),
          el("label", { class: "fe-field" }, el("span", { class: "fe-label" }, "Frame Size"), sizeSelect),
          el("div", { class: "fe-script-note" }, "Creates a 3-frame placeholder sheet to edit in Aseprite. Assign it to a class in the Class Editor."),
        ),
      ],
      {
        onOkay: () =>
          void api
            .importSprite(slug, { name: nameInput.value.trim() || "Giant Sprite", size: Number(sizeSelect.value) })
            .then(async (created) => {
              showToast(`Created giant map sprite #${created.id}`, "success");
              await reload(undefined, created.id);
              openSpriteViewer(created.id);
            })
            .catch((err) => showToast(message(err), "danger")),
      },
    );
  };

  const renderPortraits = () => {
    const q = query.trim().toLowerCase();
    const filtered = assets.portraits.filter((p) => {
      if (customOnly && p.status === "vanilla") return false;
      if (!q) return true;
      return p.name.toLowerCase().includes(q) || String(p.id).includes(q);
    });
    const current = assets.portraits.find((p) => p.id === selectedPortrait) ?? filtered[0] ?? null;
    if (current) selectedPortrait = current.id;

    const search = el("input", { class: "fe-input", placeholder: "Search portrait name or ID…", style: "max-width: 260px;" });
    search.value = query;
    search.addEventListener("input", () => {
      query = search.value;
      render();
    });
    const customCheck = el("input", { type: "checkbox" });
    customCheck.checked = customOnly;
    customCheck.addEventListener("change", () => {
      customOnly = customCheck.checked;
      render();
    });

    const toolbar = el(
      "div",
      { class: "showcase-row", style: "gap: 10px; margin-bottom: 10px; flex-wrap: wrap;" },
      search,
      el("label", { class: "fe-check-row" }, customCheck, "Custom / Edited only"),
      feBadge(`${filtered.length} / ${assets.portraits.length} PORTRAITS`, "flag"),
      feButton("+ Import New Portrait", { variant: "gold", onClick: () => openImportPortraitModal() }),
    );

    const renderInspector = (item: PortraitAsset | null) =>
      item
        ? feWindow(`Portrait #${item.id}`, [
            el(
              "div",
              { class: "showcase-col", style: "gap: 12px;" },
              el("div", { class: "showcase-row", style: "justify-content: space-between;" }, el("strong", {}, item.name), statusBadge(item.status)),
              el(
                "div",
                { class: "showcase-row", style: "align-items: flex-end; gap: 16px;" },
                el("div", { class: "fe-asset-stage-box" }, el("img", { src: assetUrl.portrait(item.id, slug, false, rev), alt: item.name, width: "160", height: "144" })),
                item.hasMini
                  ? el(
                      "div",
                      { class: "showcase-col", style: "align-items: center; gap: 4px;" },
                      el("div", { class: "fe-asset-stage-box" }, el("img", { src: assetUrl.portrait(item.id, slug, true, rev), alt: "mini", width: "64", height: "64" })),
                      el("span", { class: "fe-script-note" }, "32×32 Mini"),
                    )
                  : el("span", { class: "fe-script-note" }, "No mini-mug"),
              ),
              el(
                "div",
                { class: "showcase-row", style: "gap: 8px; flex-wrap: wrap;" },
                feButton("Edit Large (80×72) in Aseprite", {
                  variant: "primary",
                  onClick: () =>
                    attempt(async () => {
                      const res = await api.exportPortrait(slug, item.id);
                      await openInEditor(res.file);
                      await reload();
                    }),
                }),
                feButton("Edit Mini (32×32) in Aseprite", {
                  variant: "primary",
                  onClick: () =>
                    attempt(async () => {
                      const res = await api.exportPortrait(slug, item.id);
                      await openInEditor(res.mini ?? res.file);
                      await reload();
                    }),
                }),
                feButton("Clone to New Portrait", {
                  variant: "gold",
                  onClick: () =>
                    attempt(async () => {
                      const created = await api.clonePortrait(slug, item.id);
                      showToast(`Cloned to portrait #${created.id} (${created.file})`, "success");
                      await reload(created.id);
                    }),
                }),
                feButton("Import PNG…", { onClick: () => openImportPortraitModal(item) }),
                feButton("Import Mini PNG…", {
                  onClick: () =>
                    pickPng((pngBase64) =>
                      attempt(async () => {
                        await api.importPortraitMini(slug, item.id, pngBase64);
                        showToast(`Imported mini-mug for portrait #${item.id}`, "success");
                        await reload();
                      }),
                    ),
                }),
                feButton("Reload Preview", {
                  variant: "saphryn",
                  onClick: () => {
                    rev = Date.now();
                    void reload();
                    showToast("Reloaded portrait from disk");
                  },
                }),
                item.status !== "vanilla"
                  ? feButton(item.status === "edited" ? "Reset to Vanilla" : "Delete", {
                      variant: "danger",
                      onClick: () =>
                        showConfirmModal(
                          item.status === "edited" ? "Reset Portrait to Vanilla?" : "Delete Custom Portrait?",
                          [el("p", {}, `Remove custom portrait #${item.id} (${item.name})?`)],
                          {
                            onOkay: () =>
                              void api
                                .deletePortrait(slug, item.id)
                                .then(() => {
                                  showToast(`Removed custom portrait #${item.id}`, "success");
                                  return reload();
                                })
                                .catch((err) => showToast(message(err), "danger")),
                          },
                        ),
                    })
                  : null,
              ),
              el(
                "div",
                { class: "fe-script-note" },
                `Use in units.json as "portrait": ${item.id}, then reference the unit in RPGScript with +showPortrait(Unit, farLeft).`,
              ),
            ),
          ])
        : feWindow("Portrait Inspector", [el("div", { class: "fe-script-note" }, "Select a portrait from the grid.")]);

    const inspectorHost = el("div", {}, renderInspector(current));
    const cards = new Map<number, HTMLElement>();

    const grid = el(
      "div",
      { class: "fe-asset-grid", "data-kind": "portraits" },
      ...filtered.map((p) => {
        const card = el(
          "button",
          {
            type: "button",
            class: `fe-asset-card${current?.id === p.id ? " is-selected" : ""}`,
            onClick: () => {
              if (selectedPortrait !== null) cards.get(selectedPortrait)?.classList.remove("is-selected");
              selectedPortrait = p.id;
              persist();
              card.classList.add("is-selected");
              inspectorHost.replaceChildren(renderInspector(p));
            },
          },
          el("img", { src: assetUrl.portrait(p.id, slug, false, rev), alt: p.name, width: "80", height: "72", loading: "lazy" }),
          el("div", { class: "fe-asset-card__meta" }, el("span", {}, `#${p.id} ${p.name}`), p.status !== "vanilla" ? statusBadge(p.status) : null),
        );
        cards.set(p.id, card);
        return card;
      }),
    );

    const prevGrid = contentHost.querySelector<HTMLElement>('.fe-asset-grid[data-kind="portraits"]');
    if (prevGrid) portraitScrollTop = prevGrid.scrollTop;
    contentHost.replaceChildren(toolbar, el("div", { class: "fe-assets-layout" }, grid, inspectorHost));
    grid.scrollTop = portraitScrollTop;
    grid.addEventListener("scroll", () => {
      portraitScrollTop = grid.scrollTop;
    });
  };

  const renderSprites = () => {
    const q = query.trim().toLowerCase();
    const filtered = assets.sprites.filter((s) => {
      if (customOnly && s.status === "vanilla") return false;
      if (!q) return true;
      return s.name.toLowerCase().includes(q) || String(s.id).includes(q);
    });
    const current = assets.sprites.find((s) => s.id === selectedSprite) ?? filtered[0] ?? null;
    if (current) selectedSprite = current.id;

    const search = el("input", { class: "fe-input", placeholder: "Search sprite name or ID…", style: "max-width: 240px;" });
    search.value = query;
    search.addEventListener("input", () => {
      query = search.value;
      render();
    });
    const customCheck = el("input", { type: "checkbox" });
    customCheck.checked = customOnly;
    customCheck.addEventListener("change", () => {
      customOnly = customCheck.checked;
      render();
    });

    const spriteDims = (size: number): [number, number] => SPRITE_DIMS[size] ?? [16, 16];
    // Stages are 32px (times the scale), larger only for giant sprites.
    const stagePx = (size: number) => Math.round(Math.max(32, spriteDims(size)[0]) * spriteScale);
    const cardMinWidth = Math.max(96, ...filtered.map((s) => stagePx(s.size) + 24));

    const toolbar = el(
      "div",
      { class: "showcase-row", style: "gap: 10px; margin-bottom: 10px; flex-wrap: wrap;" },
      search,
      el("label", { class: "fe-check-row" }, customCheck, "Custom / Edited only"),
      ...FACTIONS.map((f) =>
        feButton(f.toUpperCase(), {
          variant: f === "player" ? "primary" : f === "enemy" ? "danger" : "success",
          active: faction === f,
          onClick: () => {
            faction = f;
            render();
          },
        }),
      ),
      el(
        "div",
        { class: "showcase-row", style: "gap: 4px; align-items: center;" },
        el("span", { class: "fe-script-note" }, "Scale:"),
        ...SPRITE_SCALES.map((sc) =>
          feButton(`${sc}×`, {
            active: spriteScale === sc,
            onClick: () => {
              spriteScale = sc;
              render();
            },
          }),
        ),
      ),
      feBadge(`${filtered.length} / ${assets.sprites.length} SPRITES`, "flag"),
      feButton("+ Import New Sprite", { variant: "gold", onClick: () => openImportSpriteModal() }),
      feButton("+ New Giant Sprite", { variant: "gold", onClick: openNewGiantSpriteModal }),
    );

    const renderInspector = (item: SpriteAsset | null) => {
      if (!item) return feWindow("Sprite Inspector", [el("div", { class: "fe-script-note" }, "Select a map sprite from the grid.")]);
      const [cw, ch] = spriteDims(item.size);
      return feWindow(`Map Sprite #${item.id}`, [
        el(
          "div",
          { class: "showcase-col", style: "gap: 12px;" },
          el(
            "div",
            { class: "showcase-row", style: "justify-content: space-between;" },
            el("strong", {}, item.name),
            el("span", {}, feBadge(SIZE_LABELS[item.size] ?? "16×16", "saphryn"), " ", statusBadge(item.status)),
          ),
          el(
            "div",
            { class: "showcase-row", style: "gap: 14px; flex-wrap: wrap;" },
            ...FACTIONS.map((f) =>
              el(
                "div",
                { class: "showcase-col", style: "align-items: center; gap: 4px;" },
                el(
                  "div",
                  { class: "fe-asset-stage-box" },
                  el(
                    "div",
                    { class: "fe-sprite-stage", style: `width: ${stagePx(item.size)}px; height: ${stagePx(item.size)}px;` },
                    el("img", {
                      src: assetUrl.mapSprite(item.id, f, slug, rev),
                      alt: f,
                      class: "fe-sprite-thumb",
                      style: `width: ${Math.round(cw * spriteScale)}px; height: ${Math.round(ch * spriteScale)}px;`,
                    }),
                  ),
                ),
                el("span", { class: "fe-script-note" }, f),
              ),
            ),
          ),
          el(
            "div",
            { class: "showcase-row", style: "gap: 8px; flex-wrap: wrap;" },
            feButton("▶ Animations & Editing", { variant: "gold", onClick: () => openSpriteViewer(item.id) }),
            feButton("Replace with PNG…", { variant: "primary", onClick: () => openImportSpriteModal(item) }),
            item.status !== "vanilla"
              ? feButton(item.status === "edited" ? "Reset to Vanilla" : "Delete", {
                  variant: "danger",
                  onClick: () =>
                    showConfirmModal(
                      item.status === "edited" ? "Reset Sprite to Vanilla?" : "Delete Custom Sprite?",
                      [el("p", {}, `Remove custom map sprite #${item.id} (${item.name})?`)],
                      {
                        onOkay: () =>
                          void api
                            .deleteSprite(slug, item.id)
                            .then(() => {
                              showToast(`Removed custom map sprite #${item.id}`, "success");
                              return reload();
                            })
                            .catch((err) => showToast(message(err), "danger")),
                      },
                    ),
                })
              : null,
          ),
        ),
      ]);
    };

    const inspectorHost = el("div", {}, renderInspector(current));
    const cards = new Map<number, HTMLElement>();

    const grid = el(
      "div",
      {
        class: "fe-asset-grid fe-asset-grid--sprites",
        "data-kind": "sprites",
        style: `grid-template-columns: repeat(auto-fill, minmax(${cardMinWidth}px, 1fr));`,
      },
      ...filtered.map((s) => {
        const [w, h] = spriteDims(s.size);
        const card = el(
          "button",
          {
            type: "button",
            class: `fe-asset-card${current?.id === s.id ? " is-selected" : ""}`,
            onClick: () => {
              if (selectedSprite !== null) cards.get(selectedSprite)?.classList.remove("is-selected");
              selectedSprite = s.id;
              persist();
              card.classList.add("is-selected");
              inspectorHost.replaceChildren(renderInspector(s));
              openSpriteViewer(s.id);
            },
          },
          el(
            "div",
            { class: "fe-sprite-stage", style: `width: ${stagePx(s.size)}px; height: ${stagePx(s.size)}px;` },
            el("img", {
              src: assetUrl.mapSprite(s.id, faction, slug, rev),
              alt: s.name,
              class: "fe-sprite-thumb",
              style: `width: ${Math.round(w * spriteScale)}px; height: ${Math.round(h * spriteScale)}px;`,
              loading: "lazy",
            }),
          ),
          el("div", { class: "fe-asset-card__meta" }, el("span", {}, `#${s.id} ${s.name}`), s.status !== "vanilla" ? statusBadge(s.status) : null),
        );
        cards.set(s.id, card);
        return card;
      }),
    );

    const prevGrid = contentHost.querySelector<HTMLElement>('.fe-asset-grid[data-kind="sprites"]');
    if (prevGrid) spriteScrollTop = prevGrid.scrollTop;
    contentHost.replaceChildren(toolbar, el("div", { class: "fe-assets-layout" }, grid, inspectorHost));
    grid.scrollTop = spriteScrollTop;
    grid.addEventListener("scroll", () => {
      spriteScrollTop = grid.scrollTop;
    });
  };

  const renderEffects = () => {
    const host = el("div", {}, "Loading effects…");
    contentHost.replaceChildren(host);
    void api
      .listEffects(slug)
      .then((list) => {
        if (tab === "effects" && host.isConnected) mountEffects(host, list);
      })
      .catch((err) => host.replaceChildren(`Could not load effects: ${message(err)}`));
  };

  const mountEffects = (host: HTMLElement, list: EffectList) => {
    const current = list.effects.find((e) => e.id === selectedEffect) ?? list.effects[0] ?? null;
    selectedEffect = current?.id ?? null;
    const run = (action: Promise<unknown>, done: string) =>
      void action
        .then(() => {
          showToast(done, "success");
          render();
        })
        .catch((err) => showToast(message(err), "danger"));

    const templateSelect = el(
      "select",
      { class: "fe-select" },
      ...list.templates.map((t) => el("option", { value: t.id }, t.name)),
    );
    const idInput = el("input", { class: "fe-input", maxlength: "32", placeholder: "new-effect-id", style: "max-width: 180px;" });
    const toolbar = el(
      "div",
      { class: "showcase-row", style: "gap: 10px; margin-bottom: 10px; flex-wrap: wrap;" },
      templateSelect,
      feButton("Export Vanilla", {
        variant: "primary",
        onClick: () => {
          selectedEffect = templateSelect.value;
          run(api.exportEffect(slug, templateSelect.value), "Effect exported (existing edits are kept)");
        },
      }),
      idInput,
      feButton("+ New Custom Effect", {
        variant: "gold",
        onClick: () => {
          const id = idInput.value.trim();
          run(
            api.newEffect(slug, { id, template: templateSelect.value }).then(() => {
              selectedEffect = id;
            }),
            `Created effect ${id}`,
          );
        },
      }),
    );

    const picker = el(
      "div",
      { class: "showcase-row", style: "gap: 6px; margin-bottom: 10px; flex-wrap: wrap;" },
      ...list.effects.map((e) =>
        feButton(`${e.id}${e.target ? " ●" : ""}`, {
          active: e.id === selectedEffect,
          onClick: () => {
            selectedEffect = e.id;
            render();
          },
        }),
      ),
    );

    host.replaceChildren(
      toolbar,
      picker,
      current
        ? effectInspector(current, run)
        : el("div", { class: "fe-script-note" }, "No effects yet. Export a vanilla effect or create a custom one."),
    );
  };

  const effectInspector = (item: EffectDoc, run: (action: Promise<unknown>, done: string) => void) => {
    const sequences = Object.keys(item.sequences);
    const image = el("img", { alt: item.id, style: "image-rendering: pixelated;" });
    const caption = el("div", { class: "fe-script-note" }, "");
    let playing = 0;

    const play = (sequence: string, variant: string) => {
      const token = ++playing;
      void api
        .getEffectFrames(slug, item.id, sequence, variant)
        .then((data) => {
          image.width = data.width * (data.width > 100 ? 1.5 : 4);
          let step = 0;
          const tick = () => {
            if (token !== playing || !caption.isConnected) return;
            const frame = data.frames[step];
            image.src = data.images[frame.image];
            caption.textContent = `${sequence} / ${variant}: step ${step + 1}/${data.frames.length}${step === data.hitFrame ? " (impact)" : ""}`;
            step = (step + 1) % data.frames.length;
            // GBA ticks are 1/60 s; hold the last step briefly before looping.
            window.setTimeout(tick, (frame.duration * 1000) / 60 + (step === 0 ? 500 : 0));
          };
          tick();
        })
        .catch((err) => {
          caption.textContent = message(err);
        });
    };
    if (!item.error) queueMicrotask(() => play(sequences[0], item.variants[0]));

    const number = (value: number | undefined, max: number) => {
      const input = el("input", { class: "fe-input", type: "number", min: "0", max: String(max), style: "width: 80px;" });
      input.value = String(value ?? 0);
      return input;
    };
    const impact = item.template !== "fire-hit"; // the hit flash itself starts at the impact
    const rule =
      item.template === "fire"
        ? "The cast steps must add up to at least 3 ticks less than the impact tick (the first \"Impact step\" durations plus \"Impact delay\"). SFX hit = Fire, hitElfire = Elfire."
        : item.template === "fire-hit"
          ? "Fire only (not Elfire). The hit steps may add up to 31 ticks."
          : "";
    const hitFrame = number(item.hitFrame ?? 0, 63);
    const hitDelay = number(item.hitDelay, 200);
    const blendMode = el(
      "select",
      { class: "fe-select" },
      ...["alpha", "additive", "opaque"].map((m) => el("option", { value: m }, m)),
    );
    blendMode.value = item.blend?.mode ?? "alpha";
    const eva = number(item.blend?.eva ?? 16, 16);
    const evb = number(item.blend?.evb ?? 16, 16);
    const durations = sequences.map((name) => {
      const input = el("input", { class: "fe-input", style: "width: 100%;" });
      input.value = item.sequences[name].map((s) => `${s.frame}:${s.duration}`).join(" ");
      return [name, input] as const;
    });
    const sounds = Object.entries(item.sfx ?? {}).map(([key, song]) => {
      const input = number(song ?? 0, 255);
      return [key, input] as const;
    });
    const field = (label: string, control: HTMLElement) =>
      el("label", { class: "fe-field" }, el("span", { class: "fe-label" }, label), control);

    const save = () => {
      const parsed = Object.fromEntries(
        durations.map(([name, input]) => [
          name,
          input.value
            .trim()
            .split(/\s+/)
            .map((pair) => {
              const [frame, duration] = pair.split(":").map(Number);
              return { frame, duration };
            }),
        ]),
      );
      run(
        api.putEffect(slug, item.id, {
          sequences: parsed,
          ...(impact ? { hitFrame: Number(hitFrame.value), hitDelay: Number(hitDelay.value) } : {}),
          blend: { mode: blendMode.value as "alpha", eva: Number(eva.value), evb: Number(evb.value) },
          sfx: Object.fromEntries(sounds.map(([key, input]) => [key, Number(input.value) || null])),
        }),
        "Saved effect.json",
      );
    };

    return feWindow(`Effect: ${item.name}`, [
      el(
        "div",
        { class: "showcase-col", style: "gap: 12px;" },
        el(
          "div",
          { class: "showcase-row", style: "gap: 8px; flex-wrap: wrap;" },
          feBadge(item.template ?? "?", "saphryn"),
          item.target ? feBadge(`REPLACES ${item.target.toUpperCase()}`, "gold") : feBadge("DRAFT (not in game)", "flag"),
          feBadge(`${item.frameCount} FRAMES`, "flag"),
        ),
        item.error ? el("div", { class: "fe-script-note" }, `Would not build: ${item.error}`) : null,
        el("div", { class: "fe-asset-stage-box" }, image),
        caption,
        el(
          "div",
          { class: "showcase-row", style: "gap: 6px; flex-wrap: wrap;" },
          ...sequences.flatMap((sequence) =>
            item.variants.map((variant) =>
              feButton(`▶ ${sequence} / ${variant}`, { onClick: () => play(sequence, variant) }),
            ),
          ),
        ),
        ...durations.map(([name, input]) => field(`"${name}" steps (frame:ticks)`, input)),
        rule ? el("div", { class: "fe-script-note" }, rule) : null,
        el(
          "div",
          { class: "showcase-row", style: "gap: 10px; flex-wrap: wrap;" },
          impact ? field("Impact step", hitFrame) : null,
          impact ? field("Impact delay", hitDelay) : null,
          field("Blend", blendMode),
          field("EVA (alpha)", eva),
          field("EVB (alpha)", evb),
          ...sounds.map(([key, input]) => field(`SFX ${key} (0 = none)`, input)),
        ),
        el(
          "div",
          { class: "showcase-row", style: "gap: 8px; flex-wrap: wrap;" },
          feButton("Save Settings", { variant: "gold", onClick: save }),
          feButton("Edit in Aseprite", {
            variant: "primary",
            onClick: () => run(api.openAssetInAseprite(slug, item.file), "Opened sheet.png — save it, then Reload Preview"),
          }),
          feButton("Reload Preview", { variant: "saphryn", onClick: () => render() }),
          item.target
            ? feButton("Make Draft", { onClick: () => run(api.putEffect(slug, item.id, { target: null }), "Effect is now a draft") })
            : feButton("Use In Game", {
                variant: "success",
                onClick: () => run(api.putEffect(slug, item.id, { target: item.template }), "Effect will be used on next build"),
              }),
          feButton("Delete", {
            variant: "danger",
            onClick: () =>
              showConfirmModal("Delete Effect?", [el("p", {}, `Delete effects/${item.id} and its edited files?`)], {
                onOkay: () => run(api.deleteEffect(slug, item.id), `Deleted effect ${item.id}`),
              }),
          }),
        ),
        el(
          "div",
          { class: "fe-script-note" },
          `${item.path} — keep it indexed with 16 colours, then Rebuild. "fire" plays for both Fire and Elfire; "warp" plays for event warps and Portals.`,
        ),
      ),
    ]);
  };

  const renderIcons = () => {
    const prevGrid = contentHost.querySelector<HTMLElement>('.fe-asset-grid[data-kind="icons"]');
    if (prevGrid) iconScrollTop = prevGrid.scrollTop;
    const host = el("div", {}, "Loading item icons…");
    // Keep the old grid on screen while re-reading, so the page does not jump.
    if (!prevGrid) contentHost.replaceChildren(host);
    void api
      .listIcons(slug)
      .then((list) => {
        if (tab !== "icons") return;
        contentHost.replaceChildren(host);
        mountIcons(host, list);
      })
      .catch((err) => contentHost.replaceChildren(`Could not load item icons: ${message(err)}`));
  };

  const mountIcons = (host: HTMLElement, list: IconList) => {
    const iconImage = (item: IconAsset, size: number) =>
      el("img", {
        src: assetUrl.projectIcon(item.id, slug, rev),
        alt: item.name,
        width: String(size),
        height: String(size),
        style: "image-rendering: pixelated;",
        loading: "lazy",
      });
    /** Re-read the icons from disk, optionally selecting another one. */
    const refresh = (pick?: number) => {
      if (pick !== undefined) selectedIcon = pick;
      rev = Date.now();
      render();
    };
    const importPng = (target?: IconAsset) =>
      pickPng((pngBase64) =>
        attempt(async () => {
          const created = await api.importIcon(slug, { pngBase64, id: target?.id });
          showToast(`Imported item icon #${created.id}`, "success");
          refresh(created.id);
        }),
      );

    const renderInspector = (item: IconAsset | null) => {
      if (!item) return feWindow("Icon Inspector", [el("div", { class: "fe-script-note" }, "Select an item icon from the grid.")]);
      const reset = item.status === "new" ? "Delete" : "Reset to Vanilla";
      return feWindow(`Item Icon #${item.id}`, [
        el(
          "div",
          { class: "showcase-col", style: "gap: 12px;" },
          el("div", { class: "showcase-row", style: "justify-content: space-between;" }, el("strong", {}, item.name), statusBadge(item.status)),
          el(
            "div",
            { class: "showcase-row", style: "align-items: flex-end; gap: 16px;" },
            el("div", { class: "fe-asset-stage-box" }, iconImage(item, 128)),
            el("div", { class: "fe-asset-stage-box" }, iconImage(item, 32)),
          ),
          el(
            "div",
            { class: "showcase-row", style: "gap: 8px; flex-wrap: wrap;" },
            feButton("Edit in Aseprite", {
              variant: "primary",
              onClick: () =>
                attempt(async () => {
                  const res = await api.exportIcon(slug, item.id);
                  await openInEditor(res.file);
                  refresh();
                }),
            }),
            feButton("Clone to New Icon", {
              variant: "gold",
              disabled: list.nextIconId === null,
              onClick: () =>
                attempt(async () => {
                  const created = await api.cloneIcon(slug, item.id);
                  showToast(`Cloned to item icon #${created.id} (${created.file})`, "success");
                  refresh(created.id);
                }),
            }),
            feButton("Import PNG…", { onClick: () => importPng(item) }),
            feButton("Reload Preview", { variant: "saphryn", onClick: () => refresh() }),
            item.status !== "vanilla"
              ? feButton(reset, {
                  variant: "danger",
                  onClick: () =>
                    showConfirmModal(`${reset}?`, [el("p", {}, `Remove custom item icon #${item.id} (${item.name})?`)], {
                      onOkay: () =>
                        attempt(async () => {
                          await api.deleteIcon(slug, item.id);
                          showToast(`Removed custom item icon #${item.id}`, "success");
                          refresh();
                        }),
                    }),
                })
              : null,
          ),
          el(
            "div",
            { class: "fe-script-note" },
            "Icons are 16×16 indexed PNGs using the shared item icon palette (index 0 is transparent). Imports are quantized to it.",
          ),
        ),
      ]);
    };

    const inspectorHost = el("div", {});
    const badgeHost = el("span", {});
    const grid = el("div", {
      class: "fe-asset-grid",
      "data-kind": "icons",
      style: "grid-template-columns: repeat(auto-fill, minmax(96px, 1fr));",
    });

    // Filtering only refills the grid, so the search box keeps its focus.
    const fill = () => {
      const q = query.trim().toLowerCase();
      const filtered = list.icons.filter((i) => {
        if (customOnly && i.status === "vanilla") return false;
        return !q || i.name.toLowerCase().includes(q) || String(i.id).includes(q);
      });
      const current = list.icons.find((i) => i.id === selectedIcon) ?? filtered[0] ?? null;
      selectedIcon = current?.id ?? null;
      const cards = new Map<number, HTMLElement>();
      grid.replaceChildren(
        ...filtered.map((item) => {
          const card = el(
            "button",
            {
              type: "button",
              class: `fe-asset-card${current?.id === item.id ? " is-selected" : ""}`,
              onClick: () => {
                if (selectedIcon !== null) cards.get(selectedIcon)?.classList.remove("is-selected");
                selectedIcon = item.id;
                persist();
                card.classList.add("is-selected");
                inspectorHost.replaceChildren(renderInspector(item));
              },
            },
            iconImage(item, 48),
            el("div", { class: "fe-asset-card__meta" }, el("span", {}, `#${item.id} ${item.name}`), item.status !== "vanilla" ? statusBadge(item.status) : null),
          );
          cards.set(item.id, card);
          return card;
        }),
      );
      badgeHost.replaceChildren(feBadge(`${filtered.length} / ${list.icons.length} ICONS`, "flag"));
      inspectorHost.replaceChildren(renderInspector(current));
      persist();
    };

    const search = el("input", { class: "fe-input", placeholder: "Search icon name or ID…", style: "max-width: 240px;" });
    search.value = query;
    search.addEventListener("input", () => {
      query = search.value;
      fill();
    });
    const customCheck = el("input", { type: "checkbox" });
    customCheck.checked = customOnly;
    customCheck.addEventListener("change", () => {
      customOnly = customCheck.checked;
      fill();
    });

    host.replaceChildren(
      el(
        "div",
        { class: "showcase-row", style: "gap: 10px; margin-bottom: 10px; flex-wrap: wrap;" },
        search,
        el("label", { class: "fe-check-row" }, customCheck, "Custom / Edited only"),
        badgeHost,
        feButton("+ Import New Icon", { variant: "gold", disabled: list.nextIconId === null, onClick: () => importPng() }),
      ),
      el("div", { class: "fe-assets-layout" }, grid, inspectorHost),
    );
    fill();
    grid.scrollTop = iconScrollTop;
    grid.addEventListener("scroll", () => {
      iconScrollTop = grid.scrollTop;
    });
  };

  const render = () => {
    persist();
    tabsHost.replaceChildren(
      ...([["portraits", `Portraits (${assets.portraits.length})`], ["sprites", `Map Sprites (${assets.sprites.length})`], ["effects", "Effects"], ["icons", "Item Icons"]] as const).map(([id, label]) =>
        el(
          "button",
          {
            type: "button",
            class: tab === id ? "fe-tab is-active" : "fe-tab",
            onClick: () => {
              tab = id;
              query = "";
              render();
            },
          },
          label,
        ),
      ),
    );
    if (tab === "portraits") renderPortraits();
    else if (tab === "sprites") renderSprites();
    else if (tab === "icons") renderIcons();
    else renderEffects();
  };

  root.replaceChildren(feWindow("Portraits & Sprites", [tabsHost, contentHost]));
  render();
}
