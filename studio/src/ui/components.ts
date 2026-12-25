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
export function showModal(title: string, body: Child[], onClose?: () => void): void {
  const onKeyDown = (e: KeyboardEvent) => {
    if (e.key === "Escape") close();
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
    if (e.key === "Escape") cancel();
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
