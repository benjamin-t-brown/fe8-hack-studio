/**
 * Portraits & Sprites Manager: browse all vanilla + custom FE8 portraits and
 * standing map sprites, and import custom PNGs (auto-quantized to 16-color GBA
 * format and packed into MyHack.gba on build).
 */
import { api, assetUrl, PortraitAsset, ProjectAssets, SpriteAsset } from "../api";
import { el, feBadge, feButton, feWindow, showConfirmModal, showToast } from "../ui/components";
import { loadViewState, saveViewState } from "../ui/persist";

const SIZE_LABELS = ["16×16", "16×32", "32×32"];
const SPRITE_DIMS: readonly [number, number][] = [
  [16, 16],
  [16, 32],
  [32, 32],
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
    tab: "portraits" as "portraits" | "sprites",
    query: "",
    customOnly: false,
    faction: "player" as (typeof FACTIONS)[number],
    spriteScale: 2,
    selectedPortrait: assets.portraits[0]?.id ?? (null as number | null),
    selectedSprite: assets.sprites[0]?.id ?? (null as number | null),
  });
  let tab: "portraits" | "sprites" = saved.tab;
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
    saveViewState(slug, "assets", { tab, query, customOnly, faction, spriteScale, selectedPortrait, selectedSprite });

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
    );
    if (override) sizeSelect.value = String(override.size);
    const fileInput = el("input", { type: "file", accept: "image/png" });
    const previewBox = el("div", { class: "fe-asset-upload-preview" }, "Choose a PNG (16×16, 16×32, 32×32, or 3-frame vertical sheet)");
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
                feButton("Replace with PNG…", { variant: "primary", onClick: () => openImportPortraitModal(item) }),
                feButton("Edit in Aseprite", {
                  onClick: () =>
                    void api
                      .exportPortrait(slug, item.id)
                      .then(async (res) => {
                        const opened = await api.openAssetInAseprite(slug, res.file);
                        showToast(
                          opened.editor === "default"
                            ? `Opened ${res.file} in default editor (set ASEPRITE_EXE for Aseprite)`
                            : `Opened ${res.file} in ${opened.editor} — Ctrl+S then Reload Preview!`,
                          "success",
                        );
                        return reload();
                      })
                      .catch((err) => showToast(message(err), "danger")),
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
    const stagePx = Math.round(32 * spriteScale);
    const cardMinWidth = Math.max(96, stagePx + 24);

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
                    { class: "fe-sprite-stage", style: `width: ${stagePx}px; height: ${stagePx}px;` },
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
            },
          },
          el(
            "div",
            { class: "fe-sprite-stage", style: `width: ${stagePx}px; height: ${stagePx}px;` },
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

  const render = () => {
    persist();
    tabsHost.replaceChildren(
      ...([["portraits", `Portraits (${assets.portraits.length})`], ["sprites", `Map Sprites (${assets.sprites.length})`]] as const).map(([id, label]) =>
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
    else renderSprites();
  };

  root.replaceChildren(feWindow("Portraits & Sprites", [tabsHost, contentHost]));
  render();
}
