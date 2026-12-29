import { feIcon, IconName } from "./icons";

/**
 * Zero-dependency TypeScript DOM helpers for FE-UI components.
 */

export type Child = Node | string | number | false | null | undefined;

export function el<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  attrs?: Record<string, string | boolean | ((e: Event) => void) | undefined>,
  ...children: Child[]
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (attrs) {
    for (const [k, v] of Object.entries(attrs)) {
      if (v === undefined || v === false) continue;
      if (k.startsWith("on") && typeof v === "function") {
        node.addEventListener(k.slice(2).toLowerCase(), v);
      } else if (v === true) {
        node.setAttribute(k, "");
      } else {
        node.setAttribute(k, String(v));
      }
    }
  }
  for (const child of children) {
    if (child === null || child === undefined || child === false) continue;
    node.append(typeof child === "string" || typeof child === "number" ? document.createTextNode(String(child)) : child);
  }
  return node;
}

export type ButtonVariant = "default" | "primary" | "danger" | "success" | "saphryn" | "gold" | "icon";

export function feButton(
  label: string | Node,
  opts: {
    variant?: ButtonVariant;
    icon?: IconName;
    disabled?: boolean;
    active?: boolean;
    title?: string;
    onClick?: () => void;
  } = {},
): HTMLButtonElement {
  const cls = ["fe-btn"];
  if (opts.variant && opts.variant !== "default") cls.push(`fe-btn--${opts.variant}`);
  if (opts.active) cls.push("is-active");
  const children: Child[] = [];
  if (opts.icon) children.push(feIcon(opts.icon, 16));
  if (label !== "") children.push(label);
  return el(
    "button",
    {
      type: "button",
      class: cls.join(" "),
      disabled: opts.disabled,
      title: opts.title,
      onClick: opts.onClick ? () => opts.onClick?.() : undefined,
    },
    ...children,
  );
}

export function feEditorIconButton(
  editor: "aseprite" | "paintdotnet",
  title: string,
  onClick: () => void,
  disabled = false,
): HTMLButtonElement {
  return el(
    "button",
    {
      type: "button",
      class: "fe-btn fe-btn--icon",
      title,
      "aria-label": title,
      disabled,
      style: "padding: 4px 6px;",
      onClick,
    },
    el("img", {
      src: editor === "aseprite" ? "/icons/aseprite.png" : "/icons/paintdotnet.png",
      alt: editor === "aseprite" ? "Aseprite" : "Paint.NET",
      width: "20",
      height: "20",
      style: `display: block;${editor === "aseprite" ? " image-rendering: pixelated;" : ""}`,
    }),
  );
}

export function feWindow(
  title: string,
  children: Child[],
  variant: "navy" | "parchment" | "inset" = "navy",
): HTMLElement {
  const cls = ["fe-window"];
  if (variant === "parchment") cls.push("fe-window--parchment");
  if (variant === "inset") cls.push("fe-window--inset");
  return el("section", { class: cls.join(" ") }, el("div", { class: "fe-window__title" }, title), ...children);
}

export function feBadge(
  text: string,
  variant: "player" | "enemy" | "npc" | "saphryn" | "gold" | "area" | "loca" | "flag" = "gold",
): HTMLSpanElement {
  return el("span", { class: `fe-badge fe-badge--${variant}` }, text);
}

export function feStatBar(
  label: string,
  value: number,
  max: number,
  color: "hp" | "gold" | "saphryn" | "danger" = "hp",
): HTMLDivElement {
  const pct = Math.max(0, Math.min(100, Math.round((value / Math.max(1, max)) * 100)));
  const fillCls = color === "hp" ? "fe-progress__fill" : `fe-progress__fill fe-progress__fill--${color}`;
  return el(
    "div",
    { class: "fe-stat-row" },
    el("span", { class: "fe-stat-label" }, label),
    el("div", { class: "fe-progress" }, el("div", { class: fillCls, style: `width: ${pct}%` })),
    el("span", { class: "fe-stat-val" }, `${value}`),
  );
}

let toastStack: HTMLDivElement | null = null;

export function showToast(message: string, tone: "info" | "success" | "danger" = "info"): void {
  if (!toastStack) {
    toastStack = el("div", { class: "fe-toast-stack" });
    document.body.append(toastStack);
  }
  const cls = tone === "info" ? "fe-toast" : `fe-toast fe-toast--${tone}`;
  const toast = el("div", { class: cls }, message);
  toastStack.append(toast);
  window.setTimeout(() => toast.remove(), 2600);
}

/**
 * Modal rule: NEVER close on backdrop click. Close only via explicit button or Escape key.
 */
export function showModal(title: string, body: Child[], onClose?: () => void): () => void {
  const onKeyDown = (e: KeyboardEvent) => {
    if (e.key === "Escape" && isTopModal(backdrop)) close();
  };
  const close = () => {
    window.removeEventListener("keydown", onKeyDown);
    backdrop.remove();
    onClose?.();
  };
  window.addEventListener("keydown", onKeyDown);
  const backdrop = el(
    "div",
    { class: "fe-modal-backdrop" },
    el(
      "div",
      { class: "fe-modal" },
      el(
        "section",
        { class: "fe-modal-frame" },
        el("div", { class: "fe-modal-frame__title" }, title),
        ...body,
        el(
          "div",
          { class: "showcase-row", style: "justify-content: flex-end; margin-top: 16px;" },
          feButton("Close", { variant: "primary", onClick: close }),
        ),
      ),
    ),
  );
  document.body.append(backdrop);
  return close;
}

/** Escape closes only the modal on top when several are stacked. */
function isTopModal(backdrop: HTMLElement): boolean {
  const open = document.querySelectorAll(".fe-modal-backdrop");
  return open[open.length - 1] === backdrop;
}

/**
 * Confirm modal rule:
 * - Buttons are ALWAYS ordered OKAY then CANCEL, right-justified.
 * - NEVER close on backdrop click; close only via OKAY, CANCEL, or Escape key.
 */
export function showConfirmModal(
  title: string,
  body: Child[],
  opts: { onOkay?: () => void; onCancel?: () => void; size?: "default" | "large" } = {},
): () => void {
  const onKeyDown = (e: KeyboardEvent) => {
    if (e.key === "Escape" && isTopModal(backdrop)) cancel();
  };
  const cleanup = () => {
    window.removeEventListener("keydown", onKeyDown);
    backdrop.remove();
  };
  const cancel = () => {
    cleanup();
    opts.onCancel?.();
  };
  window.addEventListener("keydown", onKeyDown);
  const modalCls = opts.size === "large" ? "fe-modal fe-modal--large" : "fe-modal";
  const backdrop = el(
    "div",
    { class: "fe-modal-backdrop" },
    el(
      "div",
      { class: modalCls },
      el(
        "section",
        { class: "fe-modal-frame" },
        el("div", { class: "fe-modal-frame__title" }, title),
        el("div", { class: "fe-modal-frame__body" }, ...body),
        el(
          "div",
          { class: "showcase-row", style: "justify-content: flex-end; margin-top: 16px;" },
          feButton("OKAY", {
            variant: "primary",
            onClick: () => {
              cleanup();
              opts.onOkay?.();
            },
          }),
          feButton("CANCEL", { onClick: cancel }),
        ),
      ),
    ),
  );
  document.body.append(backdrop);
  return cleanup;
}

/* ---------- Reusable VS Code-Style Ephemeral Asset Folder Tree ---------- */
export interface AssetTreeNode {
  id: string;
  name: string;
  kind: "folder" | "asset";
  parentId: string | null;
  badge?: string;
  meta?: string;
  /** Game art (e.g. an item icon) shown instead of the generic asset icon. */
  iconUrl?: string;
  /** Hides the rename pencil for assets named by their own editor. */
  fixedName?: boolean;
}

export function feAssetTree(opts: {
  nodes: AssetTreeNode[];
  selectedId: string | null;
  assetLabel?: string;
  onSelect: (node: AssetTreeNode | null) => void;
  onDoubleClickAsset?: (node: AssetTreeNode) => void;
  onChange?: (nodes: AssetTreeNode[]) => void;
  /** "+ New" creates a real asset; without it the button is hidden. */
  onCreateAsset?: (parentId: string | null) => Promise<AssetTreeNode>;
  createLabel?: string;
  /** Pass a set to keep folders collapsed across re-mounts. */
  collapsed?: Set<string>;
  /** Receives a redraw function for callers that change `nodes` or the selection themselves. */
  onReady?: (refresh: (selectedId?: string) => void) => void;
}): HTMLElement {
  const collapsed = opts.collapsed ?? new Set<string>();
  let selectedId = opts.selectedId;
  let renamingId: string | null = null;
  let filterText = "";
  let draggedId: string | null = null;

  const listEl = el("div", { class: "fe-tree" });
  const searchInput = el("input", {
    class: "fe-input",
    placeholder: `Filter ${opts.assetLabel ?? "assets"} & folders...`,
    style: "flex: 1; min-width: 160px; padding: 5px 8px; font-size: 14px;",
    onInput: (e) => {
      filterText = (e.target as HTMLInputElement).value.trim().toLowerCase();
      render();
    },
  });

  const isDescendant = (possibleChildId: string, ancestorId: string): boolean => {
    let cur = opts.nodes.find((n) => n.id === possibleChildId);
    while (cur && cur.parentId) {
      if (cur.parentId === ancestorId) return true;
      cur = opts.nodes.find((n) => n.id === cur!.parentId);
    }
    return false;
  };

  const moveNode = (sourceId: string, targetFolderId: string | null) => {
    if (sourceId === targetFolderId) return;
    if (targetFolderId && isDescendant(targetFolderId, sourceId)) return;
    const node = opts.nodes.find((n) => n.id === sourceId);
    if (!node) return;
    node.parentId = targetFolderId;
    if (targetFolderId) collapsed.delete(targetFolderId);
    opts.onChange?.(opts.nodes);
    render();
  };

  const matchesFilter = (node: AssetTreeNode): boolean => {
    if (!filterText) return true;
    if (node.name.toLowerCase().includes(filterText)) return true;
    if (node.kind === "folder") {
      return opts.nodes.some((c) => c.parentId === node.id && matchesFilter(c));
    }
    return false;
  };

  const renderBranch = (parentId: string | null, depth: number) => {
    const children = opts.nodes
      .filter((n) => n.parentId === parentId && matchesFilter(n))
      .sort((a, b) => (a.kind === b.kind ? a.name.localeCompare(b.name) : a.kind === "folder" ? -1 : 1));

    for (const node of children) {
      const isFolder = node.kind === "folder";
      const isCollapsed = !filterText && collapsed.has(node.id);
      const isSelected = node.id === selectedId;

      const row = el("div", {
        class: isSelected ? "fe-tree-row is-selected" : "fe-tree-row",
        style: `padding-left: ${8 + depth * 18}px;`,
        draggable: renamingId === node.id ? "false" : "true",
        onClick: () => {
          if (isFolder) {
            if (collapsed.has(node.id)) collapsed.delete(node.id);
            else collapsed.add(node.id);
          }
          selectedId = node.id;
          opts.onSelect(node);
          render();
        },
        onDblclick: () => {
          if (!isFolder) opts.onDoubleClickAsset?.(node);
        },
      });

      row.addEventListener("dragstart", (e) => {
        draggedId = node.id;
        e.dataTransfer?.setData("text/plain", node.id);
      });
      row.addEventListener("dragover", (e) => {
        if (!draggedId || draggedId === node.id) return;
        const dropTarget = isFolder ? node.id : node.parentId;
        if (dropTarget && isDescendant(dropTarget, draggedId)) return;
        e.preventDefault();
        row.classList.add("is-drop-target");
      });
      row.addEventListener("dragleave", () => row.classList.remove("is-drop-target"));
      row.addEventListener("drop", (e) => {
        e.preventDefault();
        row.classList.remove("is-drop-target");
        if (!draggedId) return;
        moveNode(draggedId, isFolder ? node.id : node.parentId);
        draggedId = null;
      });

      const main = el("div", { class: "fe-tree-row__main" });
      main.append(
        el("span", { class: "fe-tree-row__caret" }, isFolder ? (isCollapsed ? "▸" : "▾") : ""),
        node.iconUrl
          ? el("img", { class: "fe-gameicon", src: node.iconUrl, alt: "", width: "16", height: "16", loading: "lazy", draggable: "false" })
          : feIcon(isFolder ? (isCollapsed ? "folder" : "folderOpen") : "map", 16),
      );

      if (renamingId === node.id) {
        const input = el("input", { class: "fe-tree-rename", value: node.name });
        const commit = () => {
          if (renamingId !== node.id) return; // blur fires again while re-rendering
          const next = input.value.trim();
          if (next) node.name = next;
          renamingId = null;
          opts.onChange?.(opts.nodes);
          // Deferred: re-rendering inside a blur handler would remove the node twice.
          queueMicrotask(render);
        };
        input.addEventListener("click", (e) => e.stopPropagation());
        input.addEventListener("keydown", (e) => {
          if (e.key === "Enter") commit();
          if (e.key === "Escape") {
            e.stopPropagation();
            renamingId = null;
            render();
          }
        });
        input.addEventListener("blur", commit);
        main.append(input);
        queueMicrotask(() => {
          input.focus();
          input.select();
        });
      } else {
        main.append(el("span", { class: "fe-tree-row__name" }, node.name));
        if (node.meta) {
          main.append(el("span", { style: "font-size: 11px; color: var(--fe-text-dim);" }, node.meta));
        }
      }

      const actions = el("div", { class: "fe-tree-row__actions" });
      if (node.badge) actions.append(feBadge(node.badge, "flag"));
      if (!node.fixedName) actions.append(
        el(
          "button",
          {
            type: "button",
            class: "fe-tree-mini-btn",
            title: "Rename",
            onClick: (e) => {
              e.stopPropagation();
              renamingId = node.id;
              render();
            },
          },
          feIcon("rename", 14),
        ),
      );

      row.append(main, actions);
      listEl.append(row);

      if (isFolder && !isCollapsed) {
        renderBranch(node.id, depth + 1);
      }
    }
  };

  // Allow dropping onto empty space in the tree to move to root
  listEl.addEventListener("dragover", (e) => {
    if (e.target === listEl && draggedId) e.preventDefault();
  });
  listEl.addEventListener("drop", (e) => {
    if (e.target === listEl && draggedId) {
      e.preventDefault();
      moveNode(draggedId, null);
      draggedId = null;
    }
  });

  const render = () => {
    listEl.replaceChildren();
    renderBranch(null, 0);
  };
  render();
  opts.onReady?.((id) => {
    if (id !== undefined) selectedId = id;
    render();
  });

  const toolbar = el(
    "div",
    { class: "fe-tree-toolbar" },
    searchInput,
    feButton("+ Folder", {
      variant: "default",
      onClick: () => {
        const sel = opts.nodes.find((n) => n.id === selectedId);
        const parentId = sel ? (sel.kind === "folder" ? sel.id : sel.parentId) : null;
        const id = `dir_${Date.now()}`;
        opts.nodes.push({ id, name: "New Folder", kind: "folder", parentId });
        if (parentId) collapsed.delete(parentId);
        selectedId = id;
        renamingId = id;
        opts.onChange?.(opts.nodes);
        render();
      },
    }),
  );

  const createAsset = opts.onCreateAsset;
  if (createAsset) {
    toolbar.append(
      feButton(opts.createLabel ?? "+ New", {
        variant: "gold",
        onClick: () => {
          const sel = opts.nodes.find((n) => n.id === selectedId);
          const parentId = sel ? (sel.kind === "folder" ? sel.id : sel.parentId) : null;
          void createAsset(parentId).then((node) => {
            opts.nodes.push(node);
            if (parentId) collapsed.delete(parentId);
            selectedId = node.id;
            renamingId = node.id;
            opts.onSelect(node);
            opts.onChange?.(opts.nodes);
            render();
          });
        },
      }),
    );
  }

  return el(
    "div",
    { class: "fe-tree-wrap" },
    toolbar,
    listEl,
    el("div", { style: "font-size: 12px; color: var(--fe-text-dim);" }, "Tip: Drag any item or folder to reorganize • Use the pencil to rename • Drop on empty area for root."),
  );
}

export interface IconSelectOption {
  value: string;
  label: string;
  iconUrl?: string;
  meta?: string;
}

export interface IconSelectControl {
  element: HTMLElement;
  getValue: () => string;
  setValue: (value: string) => void;
}

/**
 * Reusable FE-UI dropdown select with an inline pixelated icon and label per option.
 * Portals its menu to document.body so it works cleanly inside modals and scroll panes.
 */
export function feIconSelect(opts: {
  options: IconSelectOption[];
  value: string;
  onChange?: (value: string) => void;
  placeholder?: string;
  searchable?: boolean;
  /** Width of the icon column in px (default 24, or 32 * iconScale when iconScale is set). */
  iconSize?: number;
  /** Optional integer/fractional pixel scale applied to natural image dimensions (e.g. 2 for 2x sprites). */
  iconScale?: number;
  style?: string;
}): IconSelectControl {
  const iconScale = opts.iconScale;
  const iconSize = opts.iconSize ?? (iconScale ? Math.round(32 * iconScale) : 24);
  const searchable = opts.searchable ?? opts.options.length > 10;
  let current = opts.value;
  let open = false;
  let menu: HTMLElement | null = null;

  const findOpt = (val: string) => opts.options.find((o) => o.value === val);

  const iconBox = (url?: string, lazy = false) =>
    el(
      "span",
      {
        class: "fe-icon-select__icon",
        style: iconScale
          ? `width: ${iconSize}px; min-height: ${Math.round(16 * iconScale)}px;`
          : `width: ${iconSize}px; height: ${iconSize}px;`,
      },
      url
        ? el("img", {
            src: url,
            alt: "",
            loading: lazy ? "lazy" : undefined,
            style: iconScale
              ? `zoom: ${iconScale};`
              : `max-width: ${iconSize}px; max-height: ${iconSize}px;`,
          })
        : null,
    );

  const trigger = el("button", {
    type: "button",
    class: "fe-icon-select__trigger",
    "aria-haspopup": "listbox",
    "aria-expanded": "false",
    style: opts.style,
  });

  const renderTrigger = () => {
    const opt = findOpt(current);
    const parts: (Node | string)[] = [
      iconBox(opt?.iconUrl),
      el("span", { class: "fe-icon-select__label" }, opt ? opt.label : (opts.placeholder ?? "Select…")),
    ];
    if (opt?.meta) parts.push(el("span", { class: "fe-icon-select__meta" }, opt.meta));
    parts.push(el("span", { class: "fe-icon-select__caret", "aria-hidden": "true" }, "▾"));
    trigger.replaceChildren(...parts);
  };

  const close = () => {
    if (!open) return;
    open = false;
    trigger.setAttribute("aria-expanded", "false");
    trigger.classList.remove("is-open");
    menu?.remove();
    menu = null;
    window.removeEventListener("mousedown", onOutside, true);
    window.removeEventListener("keydown", onKeyDown, true);
    window.removeEventListener("resize", close);
  };

  const onOutside = (e: MouseEvent) => {
    const t = e.target as Node | null;
    if (!t || trigger.contains(t) || menu?.contains(t)) return;
    close();
  };

  const onKeyDown = (e: KeyboardEvent) => {
    if (e.key === "Escape") {
      e.stopPropagation();
      close();
      trigger.focus();
    }
  };

  const pick = (val: string) => {
    const changed = val !== current;
    current = val;
    renderTrigger();
    close();
    if (changed) opts.onChange?.(val);
  };

  const openMenu = () => {
    if (open) {
      close();
      return;
    }
    open = true;
    trigger.setAttribute("aria-expanded", "true");
    trigger.classList.add("is-open");

    const rect = trigger.getBoundingClientRect();
    const maxMenuH = 300;
    const spaceBelow = window.innerHeight - rect.bottom - 8;
    const placeAbove = spaceBelow < 180 && rect.top > spaceBelow;
    const width = Math.max(rect.width, 220);
    const left = Math.min(rect.left, window.innerWidth - width - 8);

    const listEl = el("div", { class: "fe-icon-select__list", role: "listbox" });
    let filterText = "";

    const renderOptions = () => {
      const q = filterText.trim().toLowerCase();
      const visible = q
        ? opts.options.filter(
            (o) => o.label.toLowerCase().includes(q) || (o.meta && o.meta.toLowerCase().includes(q)),
          )
        : opts.options;
      if (!visible.length) {
        listEl.replaceChildren(el("div", { class: "fe-icon-select__empty" }, "No matches"));
        return;
      }
      listEl.replaceChildren(
        ...visible.map((o) =>
          el(
            "button",
            {
              type: "button",
              role: "option",
              class: `fe-icon-select__option${o.value === current ? " is-selected" : ""}`,
              onClick: () => pick(o.value),
            },
            iconBox(o.iconUrl, true),
            el("span", { class: "fe-icon-select__label" }, o.label),
            o.meta ? el("span", { class: "fe-icon-select__meta" }, o.meta) : null,
          ),
        ),
      );
    };

    const searchInput = searchable
      ? el("input", { class: "fe-input fe-icon-select__search", placeholder: "Filter…", type: "text" })
      : null;
    if (searchInput) {
      searchInput.addEventListener("input", () => {
        filterText = searchInput.value;
        renderOptions();
      });
    }

    menu = el(
      "div",
      {
        class: "fe-icon-select__menu",
        style: `left: ${Math.max(8, left)}px; width: ${width}px; ${
          placeAbove
            ? `bottom: ${window.innerHeight - rect.top + 4}px; max-height: ${Math.min(maxMenuH, rect.top - 12)}px;`
            : `top: ${rect.bottom + 4}px; max-height: ${Math.min(maxMenuH, Math.max(140, spaceBelow))}px;`
        }`,
      },
      searchInput,
      listEl,
    );

    renderOptions();
    document.body.append(menu);
    const activeEl = listEl.querySelector<HTMLElement>(".is-selected");
    activeEl?.scrollIntoView({ block: "nearest" });
    if (searchInput) searchInput.focus();

    window.addEventListener("mousedown", onOutside, true);
    window.addEventListener("keydown", onKeyDown, true);
    window.addEventListener("resize", close);
  };

  trigger.addEventListener("click", openMenu);
  renderTrigger();

  return {
    element: trigger,
    getValue: () => current,
    setValue: (val: string) => {
      current = val;
      renderTrigger();
    },
  };
}

/**
 * Reusable Sacred Stones modal picker showing a searchable grid of options with
 * inline pixelated icons (e.g. 2x class sprites, portraits, items).
 * Follows FE-UI modal rules: OKAY then CANCEL, never closes on backdrop click.
 */
export function showIconPickerModal(opts: {
  title: string;
  options: IconSelectOption[];
  value: string;
  iconScale?: number;
  iconSize?: number;
  placeholder?: string;
  onSelect: (value: string) => void;
}): void {
  const iconScale = opts.iconScale;
  const stageSize = opts.iconSize ?? (iconScale ? Math.round(32 * iconScale) : 48);
  let selected = opts.value;
  let query = "";

  const search = el("input", {
    class: "fe-input",
    placeholder: opts.placeholder ?? "Search…",
    type: "text",
  });
  const grid = el("div", {
    class: "fe-icon-picker-grid",
    style: `grid-template-columns: repeat(auto-fill, minmax(${Math.max(108, stageSize + 36)}px, 1fr));`,
  });

  const renderGrid = () => {
    const q = query.trim().toLowerCase();
    const visible = q
      ? opts.options.filter(
          (o) => o.label.toLowerCase().includes(q) || (o.meta && o.meta.toLowerCase().includes(q)),
        )
      : opts.options;
    if (!visible.length) {
      grid.replaceChildren(el("div", { class: "fe-icon-select__empty" }, "No matches"));
      return;
    }
    const cards = new Map<string, HTMLElement>();
    grid.replaceChildren(
      ...visible.map((o) => {
        const card = el(
          "button",
          {
            type: "button",
            class: `fe-asset-card${o.value === selected ? " is-selected" : ""}`,
            onClick: () => {
              cards.get(selected)?.classList.remove("is-selected");
              selected = o.value;
              card.classList.add("is-selected");
            },
          },
          el(
            "div",
            { class: "fe-sprite-stage", style: `width: ${stageSize}px; height: ${stageSize}px;` },
            o.iconUrl
              ? el("img", {
                  src: o.iconUrl,
                  alt: o.label,
                  loading: "lazy",
                  style: iconScale
                    ? `zoom: ${iconScale}; image-rendering: pixelated; display: block;`
                    : `max-width: ${stageSize}px; max-height: ${stageSize}px; image-rendering: pixelated; display: block;`,
                })
              : null,
          ),
          el(
            "div",
            { class: "fe-asset-card__meta" },
            el("span", {}, o.label),
            o.meta ? el("span", { class: "fe-script-note" }, o.meta) : null,
          ),
        );
        cards.set(o.value, card);
        return card;
      }),
    );
  };

  search.addEventListener("input", () => {
    query = search.value;
    renderGrid();
  });

  renderGrid();
  showConfirmModal(
    opts.title,
    [el("div", { class: "showcase-col", style: "gap: 10px;" }, search, grid)],
    {
      size: "large",
      onOkay: () => opts.onSelect(selected),
    },
  );
  window.setTimeout(() => {
    grid.querySelector<HTMLElement>(".is-selected")?.scrollIntoView({ block: "center" });
    search.focus();
  }, 0);
}
