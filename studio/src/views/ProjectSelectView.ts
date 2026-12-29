import { api, assetUrl, Catalog, Project } from "../api";
import { el, feBadge, feButton, feWindow, showConfirmModal, showToast } from "../ui/components";

export interface ProjectSelectOptions {
  activeSlug: string | null;
  onOpen: (project: Project) => void;
  onUpdated?: (project: Project) => void;
  onDeleted: (slug: string) => void;
}

const dim = "font-size: 13px; color: var(--fe-text-dim);";

const fail = (error: unknown) => showToast(error instanceof Error ? error.message : String(error), "danger");

/** Real FE8 art from the base ROM, drawn at 2x with hard pixel edges. */
function pixel(src: string, width: number, height: number, title: string): HTMLImageElement {
  return el("img", {
    src,
    alt: title,
    title,
    width: String(width * 2),
    height: String(height * 2),
    style: "image-rendering: pixelated;",
  });
}

function catalogWindow(catalog: Catalog): HTMLElement {
  const sprites = catalog.units.flatMap((unit) => {
    const unitClass = catalog.classes.find((c) => c.id === unit.class);
    const faction = unit.portrait === undefined ? "enemy" : "player";
    return unitClass ? [{ id: unitClass.spriteId, faction, name: unitClass.name } as const] : [];
  });
  const shown = sprites.length
    ? sprites
    : catalog.classes.slice(0, 4).map((c) => ({ id: c.spriteId, faction: "player" as const, name: c.name }));
  return feWindow(
    "Base ROM Catalog + Project Overlay",
    [
      el(
        "div",
        { class: "showcase-col" },
        el(
          "div",
          { class: "showcase-row" },
          feBadge(`${catalog.items.length} ITEMS`, "flag"),
          feBadge(`${catalog.portraits.length} PORTRAITS`, "flag"),
          feBadge(`${catalog.sprites.length} SPRITES`, "flag"),
          feBadge(`${catalog.tilesets.length} TILESETS`, "flag"),
          feBadge(`${catalog.units.length} PROJECT UNITS`, "player"),
        ),
        el(
          "div",
          { class: "showcase-row", style: "align-items: flex-end;" },
          ...catalog.characters.slice(0, 4).map((c) => pixel(assetUrl.portrait(c.portraitId), 80, 72, c.name)),
          ...shown.map((s) => {
            const image = pixel(assetUrl.mapSprite(s.id, s.faction), 16, 16, s.name);
            // Sprite frames are 16x16, 16x32 or 32x32: keep the natural size at 2x.
            image.removeAttribute("width");
            image.removeAttribute("height");
            image.addEventListener("load", () => {
              image.width = image.naturalWidth * 2;
            });
            return image;
          }),
          ...catalog.items.slice(0, 8).map((i) => pixel(assetUrl.itemIcon(i.id), 16, 16, i.name ?? `Item ${i.id}`)),
        ),
      ),
    ],
    "inset",
  );
}

function openCreateModal(onCreated: (project: Project) => void): void {
  const name = el("input", { class: "fe-input", value: "My New Campaign", maxlength: "80" });
  const template = el(
    "select",
    { class: "fe-select" },
    el("option", { value: "vanilla" }, "Clean Vanilla FE8 Catalog (0 overrides)"),
    el("option", { value: "starter" }, "1-Map Ambush Starter Slice"),
  );
  showConfirmModal(
    "Create New Hack Project",
    [
      el(
        "div",
        { class: "showcase-col" },
        el("div", { class: "fe-field" }, el("label", { class: "fe-label" }, "Project Name"), name),
        el("div", { class: "fe-field" }, el("label", { class: "fe-label" }, "Starting Template"), template),
      ),
    ],
    {
      onOkay: () => {
        api.createProject(name.value, template.value as Project["template"]).then(onCreated, fail);
      },
    },
  );
  name.select();
}

function openMetadataModal(project: Project, onSaved: (updated: Project) => void): void {
  const name = el("input", { class: "fe-input", value: project.name, maxlength: "80" });
  const author = el("input", { class: "fe-input", value: project.author ?? "", maxlength: "80", placeholder: "Optional" });
  const version = el("input", { class: "fe-input", value: project.version ?? "", maxlength: "32", placeholder: "e.g. 0.1.0" });
  const description = el("textarea", {
    class: "fe-textarea",
    rows: "3",
    maxlength: "500",
    placeholder: "Short summary of your hack...",
  });
  description.value = project.description ?? "";
  showConfirmModal(
    `Project Metadata — ${project.slug}`,
    [
      el(
        "div",
        { class: "showcase-col" },
        el("div", { class: "fe-field" }, el("label", { class: "fe-label" }, "Project Name"), name),
        el(
          "div",
          { class: "showcase-row", style: "gap: 10px;" },
          el("div", { class: "fe-field", style: "flex: 1;" }, el("label", { class: "fe-label" }, "Author"), author),
          el("div", { class: "fe-field", style: "width: 140px;" }, el("label", { class: "fe-label" }, "Version"), version),
        ),
        el("div", { class: "fe-field" }, el("label", { class: "fe-label" }, "Description"), description),
      ),
    ],
    {
      onOkay: () => {
        api
          .updateProject(project.slug, {
            name: name.value,
            author: author.value,
            version: version.value,
            description: description.value,
          })
          .then(onSaved, fail);
      },
    },
  );
  name.select();
}

export function renderProjectSelect(options: ProjectSelectOptions): HTMLElement {
  let activeSlug = options.activeSlug;
  const list = el("div", { class: "showcase-col", style: "gap: 14px;" });
  const catalogHost = el("div", {});

  const open = (project: Project) => {
    activeSlug = project.slug;
    options.onOpen(project);
    showToast(`Switched workspace to ${project.name}`, "success");
    void refresh();
  };

  const card = (project: Project) => {
    const active = project.slug === activeSlug;
    return el(
      "div",
      { class: active ? "fe-window" : "fe-window fe-window--inset", style: "padding: 14px 16px;" },
      el(
        "div",
        { class: "showcase-row", style: "justify-content: space-between; align-items: flex-start;" },
        el(
          "div",
          { class: "showcase-col", style: "gap: 4px;" },
          el(
            "div",
            { class: "showcase-row" },
            el("strong", { style: "font-family: var(--fe-font-hud); font-size: 14px; color: var(--fe-gold-bright);" }, project.name),
            project.version ? feBadge(`v${project.version}`, "flag") : null,
            active ? feBadge("ACTIVE", "player") : null,
            feBadge(`${project.chapters} CH`, "gold"),
            feBadge(`${project.maps} MAP`, "gold"),
          ),
          el(
            "div",
            { style: dim },
            [
              `projects/${project.slug}`,
              project.author ? `by ${project.author}` : null,
              `Edited ${new Date(project.updated).toLocaleString()}`,
            ]
              .filter(Boolean)
              .join("  •  "),
          ),
          project.description ? el("div", { style: "font-size: 13px; opacity: 0.9; margin-top: 2px;" }, project.description) : null,
        ),
        el(
          "div",
          { class: "showcase-row" },
          feButton("Open", { variant: "primary", icon: "folderOpen", onClick: () => open(project) }),
          feButton("Metadata", {
            onClick: () =>
              openMetadataModal(project, (updated) => {
                options.onUpdated?.(updated);
                showToast(`Saved metadata for "${updated.name}"`, "success");
                void refresh();
              }),
          }),
          feButton("Duplicate", {
            onClick: () => {
              api.duplicateProject(project.slug).then((copy) => {
                showToast(`Created projects/${copy.slug}`, "success");
                void refresh();
              }, fail);
            },
          }),
          feButton("Delete", {
            variant: "danger",
            onClick: () =>
              showConfirmModal(
                "Delete Project?",
                [el("p", { style: "margin: 0;" }, `Permanently delete "${project.name}"? The base FE8 ROM is untouched.`)],
                {
                  onOkay: () => {
                    api.deleteProject(project.slug).then(() => {
                      if (activeSlug === project.slug) activeSlug = null;
                      options.onDeleted(project.slug);
                      showToast(`Deleted ${project.name}`, "danger");
                      void refresh();
                    }, fail);
                  },
                },
              ),
          }),
        ),
      ),
    );
  };

  // Only the latest refresh may draw, so slow responses cannot show stale data.
  let generation = 0;
  async function refresh(): Promise<void> {
    const mine = ++generation;
    let projects: Project[];
    try {
      projects = await api.listProjects();
    } catch (error) {
      if (mine !== generation) return;
      catalogHost.replaceChildren();
      list.replaceChildren(
        feWindow("API Unavailable", [
          el("p", {}, `${error instanceof Error ? error.message : error}. Start it with: python server/app.py`),
          feButton("Retry", { variant: "gold", onClick: () => void refresh() }),
        ]),
      );
      return;
    }
    if (mine !== generation) return;
    list.replaceChildren(
      ...(projects.length ? projects.map(card) : [el("div", { style: dim }, "No projects yet. Create one to begin.")]),
    );
    const active = projects.find((p) => p.slug === activeSlug);
    if (!active) {
      catalogHost.replaceChildren();
      return;
    }
    try {
      const catalog = await api.getCatalog(active.slug);
      if (mine === generation) catalogHost.replaceChildren(catalogWindow(catalog));
    } catch (error) {
      if (mine === generation) {
        catalogHost.replaceChildren(el("div", { style: dim }, `Catalog unavailable: ${error instanceof Error ? error.message : error}`));
      }
    }
  }

  void refresh();

  return el(
    "div",
    { class: "mockup-shell" },
    el(
      "div",
      { class: "showcase-row", style: "justify-content: space-between;" },
      el(
        "div",
        {},
        el("div", { style: "font-family: var(--fe-font-pixel); font-size: 14px; color: var(--fe-gold-bright);" }, "SELECT PROJECT"),
        el("div", { style: `${dim} margin-top: 4px;` }, "Each project is a lightweight overlay on top of the vanilla FE8 US ROM catalog."),
      ),
      feButton("+ New Project", { variant: "gold", onClick: () => openCreateModal(open) }),
    ),
    list,
    catalogHost,
  );
}
