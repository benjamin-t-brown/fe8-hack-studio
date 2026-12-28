/**
 * Character & Unit Editor: browse/edit all 255 FE8 character records (or allocate
 * a new player-safe slot 47..58), set stats, growths, portrait, weapon ranks, and
 * configure a ready-to-place 4-slot map unit template (with optional partial item uses).
 */
import {
  api,
  assetUrl,
  Catalog,
  CharacterBaseStats,
  CharacterCatalog,
  CharacterDoc,
  CharacterFields,
  CharacterGrowths,
  ItemsFile,
  ProjectAssets,
  UnitsFile,
  UnitTemplate,
} from "../api";
import { Child, el, feBadge, feButton, feIconSelect, feWindow, IconSelectOption, showConfirmModal, showIconPickerModal, showToast } from "../ui/components";
import { loadViewState, saveViewState } from "../ui/persist";

type Filter = "all" | "edited" | "new";

const AFFINITIES: Array<[number, string]> = [
  [0, "None"],
  [1, "Fire"],
  [2, "Thunder"],
  [3, "Wind"],
  [4, "Ice"],
  [5, "Dark"],
  [6, "Light"],
  [7, "Anima"],
];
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
const BASE_STATS: Array<[keyof CharacterBaseStats, string]> = [
  ["hp", "HP"],
  ["pow", "POW"],
  ["skl", "SKL"],
  ["spd", "SPD"],
  ["def", "DEF"],
  ["res", "RES"],
  ["lck", "LCK"],
  ["con", "CON"],
];
const GROWTH_STATS: Array<[keyof CharacterGrowths, string]> = [
  ["hp", "HP%"],
  ["pow", "POW%"],
  ["skl", "SKL%"],
  ["spd", "SPD%"],
  ["def", "DEF%"],
  ["res", "RES%"],
  ["lck", "LCK%"],
];

const ATTR_FEMALE = 0x4000;

const views = new Map<string, { selected: number; filter: Filter; query: string }>();
let saving: Promise<unknown> = Promise.resolve();
export const charactersSaved = (): Promise<unknown> => saving;

export function dropCharacterSession(slug: string): void {
  views.delete(slug);
}

const fail = (error: unknown) => showToast(error instanceof Error ? error.message : String(error), "danger");
const hex = (id: number) => `0x${id.toString(16).toUpperCase().padStart(2, "0")}`;
const row = (...children: Child[]) => el("div", { class: "showcase-row", style: "gap: 8px; align-items: center;" }, ...children);
const field = (label: string, control: Node) =>
  el("div", { class: "fe-field" }, el("label", { class: "fe-label" }, label), control);
const statusBadge = (status: CharacterDoc["status"]) =>
  feBadge(status.toUpperCase(), status === "new" ? "saphryn" : status === "edited" ? "gold" : "flag");

export function renderCharacterEditor(slug: string | null, ready: Promise<unknown>): HTMLElement {
  const root = el("div", { style: "padding: 14px;" }, feWindow("Character Editor", [el("p", {}, slug ? "Loading…" : "Open a project in Project Select first.")]));
  if (!slug) return root;
  void (async () => {
    await ready;
    await saving;
    const [charCatalog, catalog, assets, units, items] = await Promise.all([
      api.getCharacterCatalog(slug),
      api.getCatalog(slug),
      api.getAssets(slug),
      api.getUnits(slug),
      api.getItems(slug),
    ]);
    if (!root.isConnected) return;
    mount(root, slug, { charCatalog, catalog, assets, units, items });
  })().catch((error) => {
    root.replaceChildren(
      feWindow("Character Editor", [el("p", {}, `Could not load characters: ${error instanceof Error ? error.message : error}`)]),
    );
  });
  return root;
}

interface State {
  charCatalog: CharacterCatalog;
  catalog: Catalog;
  assets: ProjectAssets;
  units: UnitsFile;
  items: ItemsFile;
}

function mount(root: HTMLElement, slug: string, state: State): void {
  const view =
    views.get(slug) ??
    loadViewState(slug, "characters", { selected: 1, filter: "all" as Filter, query: "" });
  views.set(slug, view);
  const persist = () => saveViewState(slug, "characters", view);

  const listHost = el("div", { class: "showcase-col", style: "gap: 8px;" });
  const detailHost = el("div", {});
  const cards = new Map<number, HTMLElement>();
  let listScrollTop = 0;

  const currentChar = () =>
    state.charCatalog.characters.find((c) => c.id === view.selected) ?? state.charCatalog.characters[0];

  const className = (id: number) => state.catalog.classes.find((c) => c.id === id)?.name ?? `Class ${id}`;

  const classOptions = (): IconSelectOption[] =>
    state.catalog.classes.map((c) => ({
      value: String(c.id),
      label: c.name,
      meta: `#${c.id}`,
      iconUrl: c.spriteId !== undefined ? assetUrl.mapSprite(c.spriteId, "player", slug) : undefined,
    }));

  const classPickerControl = (initialId: number, onChange?: (id: number) => void) => {
    let currentId = initialId;
    const pill = el("span", { class: "fe-class-pill" });
    const renderPill = () => {
      const cls = state.catalog.classes.find((c) => c.id === currentId);
      pill.replaceChildren(
        cls?.spriteId !== undefined
          ? el("img", {
              src: assetUrl.mapSprite(cls.spriteId, "player", slug),
              alt: "",
              style: "image-rendering: pixelated; display: block; max-height: 28px;",
            })
          : el("span", {}),
        el("strong", {}, cls?.name ?? `Class ${currentId}`),
        el("span", { class: "fe-script-note" }, `#${currentId}`),
      );
    };
    renderPill();
    const btn = feButton("Change Class…", {
      onClick: () =>
        showIconPickerModal({
          title: "Choose Class",
          options: classOptions(),
          value: String(currentId),
          iconScale: 2,
          placeholder: "Search classes…",
          onSelect: (val) => {
            const next = Number(val);
            if (!Number.isInteger(next) || next === currentId) return;
            currentId = next;
            renderPill();
            onChange?.(next);
          },
        }),
    });
    return {
      element: row(pill, btn),
      getValue: () => currentId,
    };
  };

  const saveCharPatch = (id: number, patch: Partial<CharacterFields>) => {
    saving = saving
      .then(async () => {
        const updated = await api.putCharacter(slug, id, patch);
        const idx = state.charCatalog.characters.findIndex((c) => c.id === id);
        if (idx >= 0) state.charCatalog.characters[idx] = updated;
        renderList(true);
        renderDetail();
      })
      .catch(fail);
  };

  const openNewCharModal = () => {
    const nameInput = el("input", { class: "fe-input", maxlength: "24", placeholder: "e.g. Bob" });
    const classSel = classPickerControl(15); // Mercenary
    const portraitSel = el(
      "select",
      { class: "fe-select" },
      el("option", { value: "0" }, "0 — None"),
      ...state.assets.portraits.map((p) => el("option", { value: String(p.id) }, `#${p.id} ${p.name}`)),
    );
    portraitSel.value = String(state.assets.portraits.find((p) => p.status !== "vanilla")?.id ?? 2);

    showConfirmModal(
      `New Character (${state.charCatalog.nextId ? `#${state.charCatalog.nextId} / ${hex(state.charCatalog.nextId)}` : "Custom"})`,
      [
        el(
          "div",
          { class: "showcase-col", style: "gap: 10px;" },
          field("Character Name", nameInput),
          field("Default Class", classSel.element),
          field("Portrait", portraitSel),
          el("div", { class: "fe-script-note" }, "Allocates a player-safe SRAM slot (47–58) with C Sword rank by default. You can tune stats, ranks, and starting inventory next."),
        ),
      ],
      {
        onOkay: () => {
          const name = nameInput.value.trim() || "Hero";
          void api
            .createCharacter(slug, {
              name,
              defaultClass: Number(classSel.getValue()) || 15,
              portraitId: Number(portraitSel.value) || 0,
            })
            .then(async (created) => {
              state.charCatalog = await api.getCharacterCatalog(slug);
              view.selected = created.id;
              view.filter = "all";
              showToast(`Created character #${created.id} "${created.name}"`, "success");
              renderList();
              renderDetail();
            })
            .catch(fail);
        },
      },
    );
  };

  const renderDetail = () => {
    persist();
    const ch = currentChar();
    if (!ch) {
      detailHost.replaceChildren(feWindow("Character", [el("div", { class: "fe-script-note" }, "Select a character.")]));
      return;
    }

    const nameInput = el("input", { class: "fe-input", maxlength: "24" });
    nameInput.value = ch.name;
    nameInput.addEventListener("change", () => {
      if (nameInput.value.trim()) saveCharPatch(ch.id, { name: nameInput.value.trim() });
    });

    const descInput = el("textarea", { class: "fe-textarea", rows: "2", maxlength: "120" });
    descInput.value = ch.description;
    descInput.addEventListener("change", () => saveCharPatch(ch.id, { description: descInput.value.trim() }));

    const classSel = classPickerControl(ch.defaultClass, (id) => saveCharPatch(ch.id, { defaultClass: id }));

    const portraitSel = el(
      "select",
      { class: "fe-select" },
      el("option", { value: "0" }, "0 — None"),
      ...state.assets.portraits.map((p) => el("option", { value: String(p.id) }, `#${p.id} ${p.name}`)),
    );
    portraitSel.value = String(ch.portraitId);
    portraitSel.addEventListener("change", () => saveCharPatch(ch.id, { portraitId: Number(portraitSel.value) }));

    const affinitySel = feIconSelect({
      options: AFFINITIES.map(([id, label]) => ({
        value: String(id),
        label,
        iconUrl: id >= 1 && id <= 7 ? assetUrl.affinityIcon(id) : undefined,
      })),
      value: String(ch.affinity),
      searchable: false,
      iconSize: 20,
      style: "min-width: 150px;",
      onChange: (val) => saveCharPatch(ch.id, { affinity: Number(val) }),
    });

    const levelInput = el("input", { class: "fe-input", type: "number", min: "1", max: "20", style: "width: 72px;" });
    levelInput.value = String(ch.baseLevel);
    levelInput.addEventListener("change", () => {
      const n = Math.max(1, Math.min(20, Math.round(Number(levelInput.value)) || 1));
      saveCharPatch(ch.id, { baseLevel: n });
    });

    const femaleCheck = el("input", { type: "checkbox" });
    femaleCheck.checked = Boolean(ch.attributes & ATTR_FEMALE);
    femaleCheck.addEventListener("change", () => {
      const attrs = femaleCheck.checked ? ch.attributes | ATTR_FEMALE : ch.attributes & ~ATTR_FEMALE;
      saveCharPatch(ch.id, { attributes: attrs });
    });

    const portraitPreview = ch.portraitId
      ? el("div", { class: "fe-asset-stage-box" }, el("img", { src: assetUrl.portrait(ch.portraitId, slug), alt: ch.name, width: "80", height: "72" }))
      : el("div", { class: "fe-asset-stage-box", style: "width: 80px; height: 72px; font-size: 11px; color: var(--fe-text-dim);" }, "No Mug");

    // Personal base stats
    const baseStatGrid = el(
      "div",
      { style: "display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 8px;" },
      ...BASE_STATS.map(([key, label]) => {
        const inp = el("input", { class: "fe-input", type: "number", min: "-30", max: "60" });
        inp.value = String(ch.baseStats[key]);
        inp.addEventListener("change", () => {
          const val = Math.max(-30, Math.min(60, Math.round(Number(inp.value)) || 0));
          saveCharPatch(ch.id, { baseStats: { ...ch.baseStats, [key]: val } });
        });
        return field(label, inp);
      }),
    );

    // Growth rates
    const growthGrid = el(
      "div",
      { style: "display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 8px;" },
      ...GROWTH_STATS.map(([key, label]) => {
        const inp = el("input", { class: "fe-input", type: "number", min: "0", max: "255" });
        inp.value = String(ch.growths[key]);
        inp.addEventListener("change", () => {
          const val = Math.max(0, Math.min(255, Math.round(Number(inp.value)) || 0));
          saveCharPatch(ch.id, { growths: { ...ch.growths, [key]: val } });
        });
        return field(label, inp);
      }),
    );

    // Weapon ranks
    const rankGrid = el(
      "div",
      { style: "display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 8px;" },
      ...WEAPON_RANK_NAMES.map((label, idx) => {
        const currentVal = ch.weaponRanks[idx] ?? 0;
        const opts = [...RANK_OPTIONS];
        if (!opts.some(([v]) => v === currentVal)) opts.push([currentVal, `${currentVal} WExp`]);
        const sel = el(
          "select",
          { class: "fe-select" },
          ...opts.map(([val, text]) => el("option", { value: String(val) }, text)),
        );
        sel.value = String(currentVal);
        sel.addEventListener("change", () => {
          const next = [...ch.weaponRanks];
          next[idx] = Number(sel.value);
          saveCharPatch(ch.id, { weaponRanks: next });
        });
        return field(label, sel);
      }),
    );

    // ----- Map Unit Template & Starting Inventory (4 slots + partial uses) -----
    const existingEntry = Object.entries(state.units.units).find(([, u]) => u.character === ch.id);
    const defaultKey = ch.name.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, "") || `char_${ch.id}`;
    const unitKeyInput = el("input", { class: "fe-input", placeholder: defaultKey, style: "max-width: 180px;" });
    unitKeyInput.value = existingEntry ? existingEntry[0] : defaultKey;

    const unitClassSel = classPickerControl(existingEntry ? existingEntry[1].class : ch.defaultClass);

    const unitLevelInput = el("input", { class: "fe-input", type: "number", min: "1", max: "20", style: "width: 72px;" });
    unitLevelInput.value = String(existingEntry ? existingEntry[1].level : ch.baseLevel);

    const vanillaItems = state.catalog.items.filter((i) => i.id < 0xbd);
    const slotControls: Array<{ itemSel: HTMLSelectElement; usesInput: HTMLInputElement }> = [];
    const existingItems = existingEntry?.[1].items ?? [];
    const existingUses = existingEntry?.[1].itemUses ?? {};

    const itemSlotsHost = el(
      "div",
      { class: "showcase-col", style: "gap: 6px;" },
      ...[0, 1, 2, 3].map((slotIdx) => {
        const itemSel = el(
          "select",
          { class: "fe-select", style: "flex: 1;" },
          el("option", { value: "" }, `Slot ${slotIdx + 1}: (empty)`),
          ...vanillaItems.map((it) =>
            el("option", { value: String(it.id) }, `${it.name} (${it.uses ? `${it.uses} uses` : "∞"})`),
          ),
        );
        const itemKey = existingItems[slotIdx];
        const mappedId = itemKey ? state.items.items[itemKey]?.id : undefined;
        if (mappedId !== undefined) itemSel.value = String(mappedId);

        const usesInput = el("input", {
          class: "fe-input",
          type: "number",
          min: "1",
          max: "99",
          placeholder: "Full",
          title: "Leave blank for full durability, or set custom starting uses (e.g. 2 of 3)",
          style: "width: 82px;",
        });
        if (existingUses[String(slotIdx)] !== undefined) {
          usesInput.value = String(existingUses[String(slotIdx)]);
        }

        slotControls.push({ itemSel, usesInput });
        return row(
          el("span", { class: "fe-script-note", style: "width: 44px;" }, `Slot ${slotIdx + 1}`),
          itemSel,
          el("span", { class: "fe-script-note" }, "Uses:"),
          usesInput,
        );
      }),
    );

    const saveUnitTemplate = async () => {
      const key = unitKeyInput.value.trim().toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, "");
      if (!key) {
        showToast("Unit template key cannot be empty", "danger");
        return;
      }
      const nextItemsMap = { ...state.items.items };
      let itemsDirty = false;
      const itemKeys: string[] = [];
      const itemUses: Record<string, number> = {};

      for (const { itemSel, usesInput } of slotControls) {
        if (!itemSel.value) continue;
        const itemId = Number(itemSel.value);
        let itemKey = Object.keys(nextItemsMap).find((k) => nextItemsMap[k].id === itemId);
        if (!itemKey) {
          const label = state.catalog.items.find((i) => i.id === itemId)?.name ?? "";
          itemKey = label.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, "") || `item_${itemId}`;
          if (nextItemsMap[itemKey]) itemKey = `item_${itemId}`;
          nextItemsMap[itemKey] = { id: itemId };
          itemsDirty = true;
        }
        const slotIndex = itemKeys.length;
        itemKeys.push(itemKey);
        const usesVal = Number(usesInput.value);
        if (usesInput.value.trim() !== "" && Number.isInteger(usesVal) && usesVal >= 1 && usesVal <= 255) {
          itemUses[String(slotIndex)] = usesVal;
        }
      }

      if (itemsDirty) {
        state.items = await api.putItems(slug, { format: 1, items: nextItemsMap });
      }

      const unitDoc: UnitTemplate = {
        character: ch.id,
        class: unitClassSel.getValue() || ch.defaultClass,
        level: Math.max(1, Math.min(20, Math.round(Number(unitLevelInput.value)) || 1)),
        items: itemKeys,
        ...(Object.keys(itemUses).length ? { itemUses } : {}),
        ...(ch.portraitId ? { portrait: ch.portraitId } : {}),
      };

      const nextUnits = { ...state.units.units };
      if (existingEntry && existingEntry[0] !== key) {
        delete nextUnits[existingEntry[0]];
      }
      nextUnits[key] = unitDoc;
      state.units = await api.putUnits(slug, { format: 1, units: nextUnits });
      showToast(`Saved map unit template "${key}" — place it in Map Editor → Units`, "success");
      renderDetail();
    };

    const resetBtn =
      ch.status !== "vanilla"
        ? feButton(ch.status === "new" ? "Delete Character" : "Reset to Vanilla", {
            variant: "danger",
            onClick: () =>
              showConfirmModal(
                ch.status === "new" ? `Delete "${ch.name}"?` : `Reset "${ch.name}" to Vanilla?`,
                [el("p", {}, `Restore slot #${ch.id} (${hex(ch.id)}) to its vanilla FE8 record?`)],
                {
                  onOkay: () => {
                    void api
                      .deleteCharacter(slug, ch.id)
                      .then(async () => {
                        state.charCatalog = await api.getCharacterCatalog(slug);
                        showToast(`Reset character #${ch.id}`, "success");
                        renderList();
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
        feWindow(`Character #${ch.id} (${hex(ch.id)})`, [
          el(
            "div",
            { class: "showcase-col", style: "gap: 12px;" },
            row(
              portraitPreview,
              el(
                "div",
                { class: "showcase-col", style: "flex: 1; gap: 8px;" },
                row(el("strong", { style: "font-size: 16px;" }, ch.name), statusBadge(ch.status), resetBtn),
                row(field("Name", nameInput), field("Default Class", classSel.element), field("Base Lv", levelInput)),
                row(
                  field("Portrait", portraitSel),
                  field("Affinity", affinitySel.element),
                  el("label", { class: "fe-check-row", style: "margin-top: 16px;" }, femaleCheck, "Female"),
                ),
              ),
            ),
            field("Description (R-Menu)", descInput),
            el("div", { class: "fe-label" }, "Personal Base Stats (added to class bases)"),
            baseStatGrid,
            el("div", { class: "fe-label" }, "Growth Rates (%)"),
            growthGrid,
            el("div", { class: "fe-label" }, "Weapon Ranks (Iron Blade requires C Sword)"),
            rankGrid,
          ),
        ]),
        feWindow("Map Unit Template & Starting Inventory", [
          el(
            "div",
            { class: "showcase-col", style: "gap: 10px;" },
            el(
              "div",
              { class: "fe-script-note" },
              existingEntry
                ? `Linked unit template "${existingEntry[0]}" — select it in Map Editor → Units to place ${ch.name} on any map.`
                : `Create a unit template in units.json so you can place ${ch.name} on maps with their starting loadout.`,
            ),
            row(field("Unit Key", unitKeyInput), field("Starting Class", unitClassSel.element), field("Start Lv", unitLevelInput)),
            el("div", { class: "fe-label" }, "Starting Inventory (up to 4 items; set Uses for partial durability like 2 of 3)"),
            itemSlotsHost,
            row(
              feButton(existingEntry ? "Save Unit Template" : "+ Create Map Unit Template", {
                variant: "gold",
                onClick: () => void saveUnitTemplate().catch(fail),
              }),
            ),
          ),
        ]),
      ),
    );
  };

  const renderList = (keepScroll = false) => {
    persist();
    const prevScrollEl = listHost.querySelector<HTMLElement>(".fe-char-list");
    if (prevScrollEl) listScrollTop = prevScrollEl.scrollTop;

    const q = view.query.trim().toLowerCase();
    const filtered = state.charCatalog.characters.filter((c) => {
      if (view.filter !== "all" && c.status !== view.filter) return false;
      if (!q) return true;
      return c.name.toLowerCase().includes(q) || String(c.id).includes(q) || className(c.defaultClass).toLowerCase().includes(q);
    });

    const search = el("input", { class: "fe-input", placeholder: "Search name, class, or ID…" });
    search.value = view.query;
    search.addEventListener("input", () => {
      view.query = search.value;
      renderList();
    });

    const filterTabs = el(
      "div",
      { class: "fe-tabs" },
      ...(["all", "edited", "new"] as Filter[]).map((f) =>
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
          `${f.toUpperCase()} (${state.charCatalog.characters.filter((c) => f === "all" || c.status === f).length})`,
        ),
      ),
    );

    cards.clear();
    const list = el(
      "div",
      { class: "fe-char-list", style: "max-height: 62vh; overflow: auto; display: flex; flex-direction: column; gap: 4px;" },
      ...filtered.map((c) => {
        const card = el(
          "button",
          {
            type: "button",
            class: `fe-unit-card${c.id === view.selected ? " is-selected" : ""}`,
            style: "text-align: left; width: 100%; color: var(--fe-text-light); font-family: var(--fe-font-ui);",
            onClick: () => {
              cards.get(view.selected)?.classList.remove("is-selected");
              view.selected = c.id;
              card.classList.add("is-selected");
              renderDetail();
            },
          },
          c.portraitId
            ? el("img", {
                src: assetUrl.portrait(c.portraitId, slug, true),
                alt: "",
                width: "32",
                height: "32",
                loading: "lazy",
                style: "image-rendering: pixelated; display: block;",
                onError: (e: Event) => {
                  const img = e.currentTarget as HTMLImageElement;
                  if (!img.dataset.fallback) {
                    img.dataset.fallback = "1";
                    img.src = assetUrl.portrait(c.portraitId, slug, false);
                  }
                },
              })
            : el("div", { style: "width: 32px; height: 32px; background: var(--fe-navy-900); border: 1px solid var(--fe-navy-600);" }),
          el(
            "div",
            { style: "min-width: 0;" },
            el("div", { style: "font-size: 15px; font-weight: 600; color: var(--fe-text-light); white-space: nowrap; overflow: hidden; text-overflow: ellipsis;" }, c.name),
            el("div", { class: "fe-script-note" }, `#${c.id} • ${className(c.defaultClass)}`),
          ),
          c.status !== "vanilla" ? statusBadge(c.status) : el("span", {}),
        );
        cards.set(c.id, card);
        return card;
      }),
    );

    listHost.replaceChildren(
      feButton(
        state.charCatalog.nextId === null
          ? "No free slots"
          : `+ New Character (#${state.charCatalog.nextId})`,
        {
          variant: "gold",
          disabled: state.charCatalog.nextId === null,
          onClick: openNewCharModal,
        },
      ),
      el("div", { class: "fe-script-note" }, `${state.charCatalog.freePlayerSlots} free player-safe slots (47–58)`),
      search,
      filterTabs,
      list,
    );
    if (keepScroll) list.scrollTop = listScrollTop;
    list.addEventListener("scroll", () => {
      listScrollTop = list.scrollTop;
    });
  };

  root.replaceChildren(
    el(
      "div",
      { style: "display: grid; grid-template-columns: 300px minmax(0, 1fr); gap: 14px; align-items: start;" },
      feWindow("Characters", [listHost]),
      detailHost,
    ),
  );
  renderList();
  renderDetail();
}
