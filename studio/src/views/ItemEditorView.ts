/**
 * Item Editor: the base ROM item catalog with project overrides and net-new items.
 * Every change is saved to items.json as soon as the field is committed.
 */
import { api, assetUrl, FolderNode, ItemCatalog, ItemDoc, ItemFields } from "../api";
import { AssetTreeNode, Child, el, feAssetTree, feBadge, feButton, feWindow, showConfirmModal, showToast } from "../ui/components";
import { loadViewState, saveViewState } from "../ui/persist";

type Filter = "all" | "edited" | "new";

const AFFINITIES = ["fire", "thunder", "wind", "ice", "dark", "light", "anima"];
const WEAPON_TYPES: Array<[number, string]> = [
  [0, "Sword"], [1, "Lance"], [2, "Axe"], [3, "Bow"], [4, "Staff"], [5, "Anima"], [6, "Light"], [7, "Dark"],
  [9, "Item"], [11, "Monster"], [12, "Ring / Special"],
];
const RANKS: Array<[number, string]> = [[0, "—"], [1, "E"], [31, "D"], [71, "C"], [121, "B"], [181, "A"], [251, "S"]];
const AOE: Array<[string, string]> = [
  ["single", "Single"], ["line2", "Line (2)"], ["cleave3", "Cleave (3)"], ["cross", "Cross"], ["blast", "Blast (3×3)"],
];
const SAPHRYN: Array<[string, string]> = [["none", "None"], ["jump", "Jump"], ["flight", "Flight"], ["artillery", "Artillery"]];

/** What survives switching tabs. */
const views = new Map<string, { selected: number; filter: Filter; collapsed: Set<string> }>();
let saving: Promise<unknown> = Promise.resolve();
/** Resolves once every item autosave has reached the server. */
export const itemsSaved = (): Promise<unknown> => saving;

export function dropItemSession(slug: string): void {
  views.delete(slug);
}

const fail = (error: unknown) => showToast(error instanceof Error ? error.message : String(error), "danger");
const hex = (id: number) => `0x${id.toString(16).toUpperCase().padStart(2, "0")}`;
const capital = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);
const typeName = (type: number) => WEAPON_TYPES.find(([id]) => id === type)?.[1] ?? `Type ${type}`;
const rankName = (rank: number) => RANKS.find(([value]) => value === rank)?.[1] ?? `${rank} WExp`;
const row = (...children: Child[]) => el("div", { class: "showcase-row", style: "gap: 8px;" }, ...children);
const field = (label: string, control: Node) =>
  el("div", { class: "fe-field" }, el("label", { class: "fe-label" }, label), control);
const statusBadge = (item: ItemDoc) =>
  feBadge(item.status.toUpperCase(), item.status === "new" ? "saphryn" : item.status === "edited" ? "gold" : "flag");

function icon(src: string, size = 32): HTMLImageElement {
  return el("img", { class: "fe-gameicon", src, alt: "", width: String(size), height: String(size) });
}
const itemIcon = (item: ItemDoc, size?: number) => icon(assetUrl.itemIcon(item.iconSource), size);

export function renderItemEditor(slug: string | null, ready: Promise<unknown>): HTMLElement {
  const root = el("div", {}, feWindow("Item Editor", [el("p", {}, slug ? "Loading…" : "Open a project in Project Select first.")]));
  if (!slug) return root;
  void (async () => {
    await ready;
    await saving;
    const [catalog, folders] = await Promise.all([api.getItemCatalog(slug), api.getFolders(slug)]);
    mount(root, slug, catalog, folders.items ?? []);
  })().catch((error) => {
    root.replaceChildren(feWindow("Item Editor", [el("p", {}, `Could not load items: ${error instanceof Error ? error.message : error}`)]));
  });
  return root;
}

function mount(root: HTMLElement, slug: string, catalog: ItemCatalog, stored: FolderNode[]): void {
  const persisted = loadViewState(slug, "items", { selected: 1, filter: "all" as Filter });
  const view = views.get(slug) ?? { selected: persisted.selected, filter: persisted.filter, collapsed: new Set<string>() };
  views.set(slug, view);
  const persist = () => saveViewState(slug, "items", { selected: view.selected, filter: view.filter });

  const current = () => catalog.items.find((i) => i.id === view.selected) ?? catalog.items[0];

  // ----- Virtual folders: folders plus the items that were moved into one -----
  const folderNodes = stored.filter((n) => n.kind === "folder");
  const placement = new Map(stored.filter((n) => n.kind === "asset").map((n) => [n.id, n.parentId]));
  const nodes: AssetTreeNode[] = [];

  const assetNode = (item: ItemDoc): AssetTreeNode => ({
    id: `item_${item.id}`,
    name: item.name,
    kind: "asset",
    parentId: placement.get(`item_${item.id}`) ?? null,
    iconUrl: assetUrl.itemIcon(item.iconSource),
    fixedName: true,
    meta: hex(item.id),
    badge: item.status === "vanilla" ? undefined : item.status.toUpperCase(),
  });

  const fillTree = () => {
    nodes.splice(
      0,
      nodes.length,
      ...folderNodes.map((n) => ({ ...n })),
      ...catalog.items.filter((i) => view.filter === "all" || i.status === view.filter).map(assetNode),
    );
  };
  fillTree();

  const saveFolders = () => {
    folderNodes.splice(0, folderNodes.length);
    for (const { id, name, kind, parentId } of nodes) {
      if (kind === "folder") folderNodes.push({ id, name, kind, parentId });
      else placement.set(id, parentId);
    }
    const items: FolderNode[] = [...folderNodes];
    for (const item of catalog.items) {
      const id = `item_${item.id}`;
      const parentId = placement.get(id);
      if (parentId) items.push({ id, name: item.name, kind: "asset", parentId });
    }
    saving = saving.then(() => api.putFolders(slug, { items })).catch(fail);
  };

  let refreshTree: (selectedId?: string) => void = () => {};
  const tree = feAssetTree({
    nodes,
    selectedId: `item_${view.selected}`,
    assetLabel: "items",
    collapsed: view.collapsed,
    onReady: (refresh) => (refreshTree = refresh),
    onSelect: (node) => {
      if (node?.kind !== "asset") return;
      view.selected = Number(node.id.slice("item_".length));
      persist();
      renderDetail();
    },
    onChange: saveFolders,
  });

  const filterRow = el("div", { class: "fe-tabs" });
  const newRow = el("div", { class: "showcase-col", style: "gap: 6px;" });
  const headerHost = el("div", {});
  const formHost = el("div", { class: "showcase-col" });
  const helpHost = el("div", {});

  const renderList = () => {
    fillTree();
    refreshTree();
    filterRow.replaceChildren(
      ...(["all", "edited", "new"] as Filter[]).map((filter) =>
        el(
          "button",
          {
            type: "button",
            class: view.filter === filter ? "fe-tab is-active" : "fe-tab",
            onClick: () => {
              view.filter = filter;
              persist();
              renderList();
            },
          },
          `${filter.toUpperCase()} (${catalog.items.filter((i) => filter === "all" || i.status === filter).length})`,
        ),
      ),
    );
    newRow.replaceChildren(
      feButton(catalog.nextId === null ? "No free item IDs" : `+ New Item (${hex(catalog.nextId)})`, {
        variant: "gold",
        disabled: catalog.nextId === null,
        title: "Starts as a copy of the selected vanilla item's stats",
        onClick: createItem,
      }),
      el("div", { style: "font-size: 12px; color: var(--fe-text-dim);" }, `${catalog.freeSlots} free item slots left (0xBD–0xFE)`),
    );
  };

  const reload = async (select: number) => {
    catalog = await api.getItemCatalog(slug);
    view.selected = select;
    renderList();
    refreshTree(`item_${select}`);
    renderDetail();
  };

  const run = (task: () => Promise<unknown>) => {
    saving = saving.then(task).catch(fail);
  };

  function createItem(): void {
    const selected = current();
    const template = selected.status === "new" ? selected.iconSource : selected.id;
    run(async () => {
      const item = await api.createItem(slug, { template, name: "New Item" });
      view.filter = "all";
      await reload(item.id);
      showToast(`Allocated item ${hex(item.id)}`, "success");
    });
  }

  /** Save some fields of one item; the form keeps focus, header and preview refresh. */
  const patch = (id: number, fields: Partial<ItemFields>) =>
    run(async () => {
      let saved: ItemDoc;
      try {
        saved = await api.putItem(slug, id, fields);
      } catch (error) {
        renderDetail();
        throw error;
      }
      catalog.items = catalog.items.map((i) => (i.id === id ? saved : i));
      renderList();
      if (view.selected === id) {
        renderHeader();
        renderHelp();
      }
    });

  const renderHeader = () => {
    const item = current();
    const action =
      item.status === "new"
        ? feButton("Delete Item", {
            variant: "danger",
            onClick: () =>
              showConfirmModal("Delete Net-New Item?", [el("p", {}, `Delete ${item.name} (${hex(item.id)})?`)], {
                onOkay: () =>
                  run(async () => {
                    await api.deleteItem(slug, item.id);
                    await reload(1);
                    placement.delete(`item_${item.id}`);
                    saveFolders(); // the freed ID must not inherit this folder
                  }),
              }),
          })
        : feButton("Reset to Vanilla", {
            disabled: item.status !== "edited",
            onClick: () =>
              showConfirmModal("Reset to Vanilla?", [el("p", {}, `Discard every change to ${item.name}?`)], {
                onOkay: () =>
                  run(async () => {
                    await api.deleteItem(slug, item.id);
                    await reload(item.id);
                  }),
              }),
          });
    headerHost.replaceChildren(
      el(
        "div",
        { class: "showcase-row", style: "justify-content: space-between;" },
        row(itemIcon(item, 48), el("strong", { class: "fe-itemtitle" }, `${item.name} (${hex(item.id)})`), statusBadge(item)),
        action,
      ),
    );
  };

  const renderForm = () => {
    const item = current();
    const id = item.id;
    const set = <K extends keyof ItemFields>(key: K, value: ItemFields[K]) => patch(id, { [key]: value });

    const text = (key: "name" | "description", limit: number, multiline = false) => {
      const control = multiline
        ? el("textarea", { class: "fe-textarea", rows: "3", maxlength: String(limit) })
        : el("input", { class: "fe-input", maxlength: String(limit) });
      control.value = item[key];
      control.addEventListener("change", () => set(key, control.value));
      return control;
    };
    type NumberKey = "might" | "hit" | "crit" | "weight" | "uses" | "minRange" | "maxRange" | "price" | "wexp";
    const number = (label: string, key: NumberKey, max = 255) => {
      const control = el("input", { class: "fe-input", type: "number", min: "0", max: String(max) });
      control.value = String(item[key]);
      control.addEventListener("change", () => set(key, Math.min(max, Math.max(0, Math.round(Number(control.value) || 0)))));
      return field(label, control);
    };
    const choose = <T extends string | number>(options: Array<[T, string]>, value: T, onChange: (value: T) => void) => {
      const all = options.some(([v]) => v === value) ? options : [...options, [value, String(value)] as [T, string]];
      const control = el("select", { class: "fe-select" }, ...all.map(([v, label]) => el("option", { value: String(v) }, label)));
      control.value = String(value);
      control.addEventListener("change", () => onChange(all.find(([v]) => String(v) === control.value)![0]));
      return control;
    };
    const check = (label: string, key: "counter" | "rankless") => {
      const box = el("input", { type: "checkbox" });
      box.checked = item[key];
      box.addEventListener("change", () => set(key, box.checked));
      return el("label", { class: "fe-check-row" }, box, label);
    };

    const elementIcon = el("span", {});
    const splitBadge = feBadge("", "enemy");
    const split = el("input", { class: "fe-range", type: "range", min: "0", max: "100", step: "10" });
    split.value = String(item.split);
    let element = item.element;
    const showSplit = () => {
      const share = Number(split.value);
      const name = element === "none" ? "ELEMENT" : element.toUpperCase();
      splitBadge.textContent = `${100 - share}% PHYS / ${share}% ${name}`;
      const index = AFFINITIES.indexOf(element);
      elementIcon.replaceChildren(...(index < 0 ? [] : [icon(assetUrl.affinityIcon(index + 1))]));
    };
    split.addEventListener("input", showSplit);
    split.addEventListener("change", () => set("split", Number(split.value)));
    showSplit();

    const iconChoices = catalog.items
      .filter((i) => i.status !== "new")
      .map((i): [number, string] => [i.id, `${hex(i.id)} ${i.name}`]);

    formHost.replaceChildren(
      el(
        "div",
        { class: "fe-formgrid" },
        field("Name", text("name", 30)),
        field("Weapon Type", choose(WEAPON_TYPES, item.weaponType, (v) => set("weaponType", v))),
        field("Weapon Rank", choose(RANKS, item.rank, (v) => set("rank", v))),
        field("Icon (from base item)", choose(iconChoices, item.iconSource, (v) => set("iconSource", v))),
        number("Might", "might"),
        number("Hit", "hit"),
        number("Crit", "crit"),
        number("Weight", "weight"),
        number("Uses", "uses"),
        number("Min Range", "minRange", 15),
        number("Max Range (0 = Mag/2)", "maxRange", 15),
        number("Cost per Use", "price", 65535),
        number("Weapon EXP", "wexp"),
      ),
      field("Description", text("description", 200, true)),
      feWindow(
        "Custom Mechanics Profile",
        [
          el(
            "div",
            { class: "showcase-col" },
            row(check("Counter-Eligible", "counter"), check("Rankless (skip rank & WExp)", "rankless")),
            el(
              "div",
              { class: "fe-formgrid" },
              field("AoE Pattern", choose(AOE, item.aoe, (v) => set("aoe", v))),
              field(
                "Element (vs. Affinity)",
                choose(
                  ["none", ...AFFINITIES].map((a): [string, string] => [a, capital(a)]),
                  item.element,
                  (v) => {
                    element = v;
                    showSplit();
                    set("element", v);
                  },
                ),
              ),
              field("Saphryn Fragment Ability", choose(SAPHRYN, item.saphryn, (v) => set("saphryn", v))),
            ),
            row(el("span", { class: "fe-label" }, "Elemental Damage Split"), elementIcon, splitBadge),
            split,
          ),
        ],
        "inset",
      ),
    );
  };

  const renderHelp = () => {
    const item = current();
    const weapon = item.weaponType <= 7 || item.might > 0;
    // Max range 0 is FE8's marker for Mag/2 (Physic, Rescue and other ranged staves).
    const range =
      item.maxRange === 0 && item.minRange === 1
        ? "1-Mag/2"
        : item.minRange === item.maxRange
          ? `${item.minRange}`
          : `${item.minRange}-${item.maxRange}`;
    const stats: Array<[string, string | number]> = [
      [typeName(item.weaponType), item.rankless ? "—" : rankName(item.rank)],
      ["Rng", range],
      ["Wt", item.weight],
      ["Mt", item.might],
      ["Hit", item.hit],
      ["Crit", item.crit],
    ];
    const notes = [
      item.split > 0 && item.element !== "none" ? `${item.split}% ${capital(item.element)} damage.` : "",
      item.aoe !== "single" ? `${AOE.find(([v]) => v === item.aoe)?.[1]} attack.` : "",
      weapon && !item.counter ? "Cannot counter." : "",
      item.saphryn !== "none" ? `Saphryn: ${capital(item.saphryn)}.` : "",
    ].filter(Boolean);
    helpHost.replaceChildren(
      el(
        "div",
        { class: "fe-helpbox fe-rinfo" },
        el("div", { class: "fe-helpbox__header" }, "R-INFO PREVIEW"),
        row(itemIcon(item, 32), el("strong", {}, item.name)),
        weapon
          ? el(
              "div",
              { class: "fe-rinfo__stats" },
              ...stats.map(([label, value]) => el("span", {}, el("b", {}, `${label} `), `${value}`)),
            )
          : "",
        el("div", { style: "white-space: pre-line;" }, item.description),
        notes.length ? el("div", {}, notes.join(" ")) : "",
      ),
    );
  };

  function renderDetail(): void {
    renderHeader();
    renderForm();
    renderHelp();
  }

  root.replaceChildren(
    el(
      "div",
      { class: "mockup-2pane fe-itemeditor" },
      feWindow("Item Catalog", [el("div", { class: "showcase-col" }, filterRow, newRow, tree)]),
      feWindow("Item Inspector", [
        el(
          "div",
          { class: "showcase-col" },
          headerHost,
          formHost,
          helpHost,
          el(
            "div",
            { style: "font-size: 12px; color: var(--fe-text-dim);" },
            "Changes save to items.json immediately. Item stats and mechanics are not compiled into the ROM yet.",
          ),
        ),
      ]),
    ),
  );
  renderList();
  renderDetail();
}
