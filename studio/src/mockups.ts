import { el, feBadge, feButton, feStatBar, feWindow, showConfirmModal, showToast } from "./ui/components";

/* ==========================================================================
   3. CUTSCENE EDITOR MOCKUP
   ========================================================================== */
export function renderCutsceneEditor(): HTMLElement {
  const steps = [
    { op: "FADE", badge: "flag" as const, summary: "Fade in from black (speed 16)", speaker: "Seth", text: "(Scene fades in on The Quiet Road...)", emote: "None" },
    { op: "CAMERA", badge: "area" as const, summary: "Pan camera to (11, 6)", speaker: "Seth", text: "(Camera pans across the empty bridge...)", emote: "None" },
    { op: "EMOTE", badge: "saphryn" as const, summary: "Eirika: Shock (!) + step back", speaker: "Eirika", text: "(Eirika flashes [!] emote & steps back 1 tile)", emote: "Shock (!)" },
    { op: "LOAD1", badge: "enemy" as const, summary: "Spawn wave 'ambush' (3 units)", speaker: "Eirika", text: "An ambush! Watch the bridge!", emote: "Shock (!)" },
    { op: "SAY", badge: "player" as const, summary: "Seth: \"The road is far too quiet...\"", speaker: "Seth", text: "The road is far too quiet. Watch the crossing ahead, and that old switch.", emote: "Serious" },
    { op: "FLAG", badge: "gold" as const, summary: "Set Flag 8 (ambush_triggered)", speaker: "Seth", text: "(Flag 8 enabled — Defeat-All victory now armed)", emote: "None" },
  ];

  let selStep = 4;
  const stageText = el("p", { class: "fe-dialogue__text" });
  const stageEmote = el("div", {});
  const timelineHost = el("div", { class: "showcase-col", style: "gap: 6px;" });
  const propsHost = el("div", { class: "showcase-col" });

  const renderAll = () => {
    const cur = steps[selStep];
    stageText.replaceChildren(cur.text, el("span", { class: "fe-dialogue__caret", "aria-hidden": "true" }));
    stageEmote.replaceChildren(feBadge(`STEP ${selStep + 1}/${steps.length}: ${cur.op}`, cur.badge), " ", feBadge(`POSE: ${cur.emote}`, "saphryn"));

    timelineHost.replaceChildren(
      ...steps.map((s, idx) =>
        el(
          "div",
          {
            class: idx === selStep ? "fe-script-step is-selected-row" : "fe-script-step",
            style: "cursor: pointer;",
            onClick: () => {
              selStep = idx;
              renderAll();
            },
          },
          el("div", { class: "fe-script-step__left" }, el("span", { style: "font-family: var(--fe-font-hud); font-size: 10px; color: var(--fe-text-dim);" }, `${idx + 1}.`), feBadge(s.op, s.badge), el("span", {}, s.summary)),
          el("div", { class: "showcase-row", style: "gap: 4px;" }, feButton("▲", { variant: "icon" }), feButton("▼", { variant: "icon" })),
        ),
      ),
    );

    propsHost.replaceChildren(
      el("div", { class: "fe-field" }, el("label", { class: "fe-label" }, "Command Type"), el("input", { class: "fe-input", value: cur.op })),
      el(
        "div",
        { class: "fe-field" },
        el("label", { class: "fe-label" }, "Speaker Portrait (Base ROM + Custom)"),
        el(
          "select",
          { class: "fe-select" },
          el("option", { selected: cur.speaker === "Seth" }, "0x04 — Seth (Vanilla)"),
          el("option", { selected: cur.speaker === "Eirika" }, "0x02 — Eirika (Vanilla)"),
          el("option", {}, "0xAB — Custom Commander (New)"),
        ),
      ),
      el(
        "div",
        { class: "fe-field" },
        el("label", { class: "fe-label" }, "Sprite Pose / Emote (FF4-style)"),
        el(
          "select",
          { class: "fe-select" },
          el("option", {}, "None"),
          el("option", {}, "Shock (!) + Hop"),
          el("option", {}, "Sweat Drop"),
          el("option", {}, "Kneel / Injured"),
          el("option", {}, "Raise Weapon"),
        ),
      ),
      el("div", { class: "fe-field" }, el("label", { class: "fe-label" }, "Dialogue Text (GBA 2-line width)"), el("textarea", { class: "fe-textarea", rows: "3" }, cur.text)),
      el("div", { class: "fe-label" }, "Compiled Bytecode Preview"),
      el("pre", { class: "mockup-code" }, `TEXTSTART\nTEXTSHOW 0x0903 ; ch01_opening\nTEXTEND\nREMA`),
    );
  };
  renderAll();

  return el(
    "div",
    { class: "mockup-3pane" },
    // Left rail: scripts + insert palette
    feWindow("Scripts & Insert", [
      el(
        "div",
        { class: "showcase-col" },
        el("div", { class: "fe-label" }, "Chapter Scripts"),
        feButton("opening (6 steps)", { variant: "primary" }),
        feButton("ambush (4 steps)"),
        feButton("victory (2 steps)"),
        feButton("+ New Script", { variant: "gold", onClick: () => showToast("Created script 'mid_boss'") }),
        el("div", { class: "fe-label", style: "margin-top: 8px;" }, "Add Step"),
        el(
          "div",
          { class: "showcase-row", style: "gap: 6px;" },
          ...["SAY", "MOVE", "EMOTE", "CAMERA", "LOAD1", "FLAG", "BGM", "CHOICE", "ASMC"].map((op) =>
            feButton(`+ ${op}`, { variant: "icon", onClick: () => showToast(`Inserted ${op} step`) }),
          ),
        ),
      ),
    ]),
    // Center: GBA stage + timeline
    el(
      "div",
      { class: "showcase-col" },
      feWindow("Live GBA Stage Preview (240×160)", [
        el("div", { class: "showcase-row", style: "justify-content: space-between; margin-bottom: 10px;" }, stageEmote, el("div", { class: "showcase-row", style: "gap: 6px;" }, feButton("⏮", { variant: "icon" }), feButton("▶ Play", { variant: "success" }), feButton("⏭", { variant: "icon" }))),
        el(
          "div",
          { class: "fe-dialogue-stage" },
          el("div", { class: "fe-dialogue-bubble" }, stageText),
          el(
            "div",
            { class: "fe-dialogue-cast" },
            el("div", { class: "fe-dialogue__portrait" }, "80×72\nSETH"),
            el("div", { class: "fe-dialogue__portrait", style: "opacity: 0.55;" }, "80×72\nEIRIKA"),
          ),
        ),
      ]),
      feWindow("Timeline (Click any step to preview)", [timelineHost]),
    ),
    // Right: step properties
    feWindow("Step Properties", [propsHost]),
  );
}

/* ==========================================================================
   4. ITEM EDITOR MOCKUP
   ========================================================================== */
export function renderItemEditor(): HTMLElement {
  const items = [
    { id: "0x01", name: "Iron Sword", kind: "Sword", status: "VANILLA" as const, mt: 5, hit: 90, crit: 0, wt: 5, uses: 46, split: 0, counter: true, aoe: "Single" },
    { id: "0x09", name: "Rapier", kind: "Sword", status: "EDITED" as const, mt: 8, hit: 95, crit: 10, wt: 5, uses: 40, split: 0, counter: true, aoe: "Single" },
    { id: "0xBD", name: "Ember Halberd", kind: "Lance", status: "NEW" as const, mt: 11, hit: 80, crit: 5, wt: 10, uses: 25, split: 50, counter: true, aoe: "Cleave (3)" },
    { id: "0xBE", name: "Gale Fragment", kind: "Saphryn", status: "NEW" as const, mt: 0, hit: 100, crit: 0, wt: 2, uses: 10, split: 0, counter: false, aoe: "Single" },
    { id: "0xBF", name: "Flintlock Carbine", kind: "Rankless", status: "NEW" as const, mt: 9, hit: 75, crit: 15, wt: 8, uses: 20, split: 30, counter: false, aoe: "Line (2)" },
  ];

  let selIdx = 2;
  const listHost = el("div", { class: "showcase-col", style: "gap: 6px;" });
  const detailHost = el("div", { class: "showcase-col" });

  const renderAll = () => {
    const it = items[selIdx];
    listHost.replaceChildren(
      ...items.map((row, idx) =>
        el(
          "div",
          {
            class: idx === selIdx ? "fe-unit-card is-selected" : "fe-unit-card",
            style: "grid-template-columns: 36px 1fr auto;",
            onClick: () => {
              selIdx = idx;
              renderAll();
            },
          },
          el("div", { class: "fe-unit-card__sprite" }, row.id),
          el("div", {}, el("strong", {}, row.name), el("div", { style: "font-size: 12px; color: var(--fe-text-dim);" }, row.kind)),
          feBadge(row.status, row.status === "NEW" ? "saphryn" : row.status === "EDITED" ? "gold" : "flag"),
        ),
      ),
    );

    const splitBadge = feBadge(`${100 - it.split}% PHYS / ${it.split}% FIRE`, "enemy");
    detailHost.replaceChildren(
      el(
        "div",
        { class: "showcase-row", style: "justify-content: space-between;" },
        el("div", { class: "showcase-row" }, el("div", { class: "fe-unit-card__sprite" }, "16×16"), el("strong", { style: "font-family: var(--fe-font-hud); font-size: 15px; color: var(--fe-gold-bright);" }, `${it.name} (${it.id})`), feBadge(it.status, it.status === "NEW" ? "saphryn" : it.status === "EDITED" ? "gold" : "flag")),
        el(
          "div",
          { class: "showcase-row" },
          it.status === "EDITED"
            ? feButton("Reset to Vanilla", { onClick: () => showToast(`Reset ${it.name} to vanilla FE8 stats`) })
            : feButton("Delete Item", {
                variant: "danger",
                disabled: it.status === "VANILLA",
                onClick: () => showConfirmModal("Delete Net-New Item?", [el("p", { style: "margin: 0;" }, `Delete ${it.name} (${it.id})?`)], { onOkay: () => showToast(`Deleted ${it.name}`, "danger") }),
              }),
        ),
      ),
      el(
        "div",
        { style: "display: grid; grid-template-columns: repeat(auto-fit, minmax(130px, 1fr)); gap: 10px;" },
        el("div", { class: "fe-field" }, el("label", { class: "fe-label" }, "Name"), el("input", { class: "fe-input", value: it.name })),
        el(
          "div",
          { class: "fe-field" },
          el("label", { class: "fe-label" }, "Weapon Type"),
          el(
            "select",
            { class: "fe-select" },
            ...["Sword", "Lance", "Axe", "Bow", "Rankless (Custom)", "Saphryn Fragment"].map((k) => el("option", { selected: k.startsWith(it.kind) }, k)),
          ),
        ),
        el("div", { class: "fe-field" }, el("label", { class: "fe-label" }, "Might"), el("input", { class: "fe-input", type: "number", value: String(it.mt) })),
        el("div", { class: "fe-field" }, el("label", { class: "fe-label" }, "Hit"), el("input", { class: "fe-input", type: "number", value: String(it.hit) })),
        el("div", { class: "fe-field" }, el("label", { class: "fe-label" }, "Crit"), el("input", { class: "fe-input", type: "number", value: String(it.crit) })),
        el("div", { class: "fe-field" }, el("label", { class: "fe-label" }, "Weight / Uses"), el("input", { class: "fe-input", value: `${it.wt} / ${it.uses}` })),
      ),
      feWindow(
        "Custom Mechanics Profile",
        [
          el(
            "div",
            { class: "showcase-col" },
            el(
              "div",
              { class: "showcase-row" },
              el("label", { class: "fe-check-row" }, el("input", { type: "checkbox", checked: it.counter }), "Counter-Eligible Weapon"),
              el("label", { class: "fe-check-row" }, el("input", { type: "checkbox", checked: it.kind === "Rankless" }), "Skip Rank & WExp"),
            ),
            el(
              "div",
              { style: "display: grid; grid-template-columns: 1fr 1fr; gap: 10px;" },
              el(
                "div",
                { class: "fe-field" },
                el("label", { class: "fe-label" }, "Target / AoE Pattern"),
                el("select", { class: "fe-select" }, ...["Single", "Line (2)", "Cleave (3)", "Cross"].map((p) => el("option", { selected: p === it.aoe }, p))),
              ),
              el(
                "div",
                { class: "fe-field" },
                el("label", { class: "fe-label" }, "Elemental Type (vs. Affinity)"),
                el("select", { class: "fe-select" }, el("option", {}, "Fire"), el("option", {}, "Thunder"), el("option", {}, "Ice"), el("option", {}, "Light"), el("option", {}, "Dark")),
              ),
            ),
            el(
              "div",
              { class: "fe-field" },
              el("div", { class: "showcase-row", style: "justify-content: space-between;" }, el("label", { class: "fe-label" }, "Damage Split Ratio"), splitBadge),
              el("input", {
                class: "fe-range",
                type: "range",
                min: "0",
                max: "100",
                step: "10",
                value: String(it.split),
                onInput: (e) => {
                  const v = Number((e.target as HTMLInputElement).value);
                  splitBadge.textContent = `${100 - v}% PHYS / ${v}% FIRE`;
                },
              }),
            ),
          ),
        ],
        "inset",
      ),
      el(
        "div",
        { class: "fe-helpbox", style: "max-width: 100%;" },
        el("div", { class: "fe-helpbox__header" }, `IN-GAME R-INFO PREVIEW — ${it.name.toUpperCase()}`),
        el("div", { class: "showcase-col", style: "gap: 4px;" }, feStatBar("MT", it.mt, 20, "gold"), feStatBar("HIT", it.hit, 100, "hp")),
        el("div", { style: "font-size: 14px; margin-top: 6px;" }, `Deals ${100 - it.split}% Physical / ${it.split}% Fire (${it.aoe}). ${it.counter ? "Allows retaliation." : "Cannot counter-attack."}`),
      ),
    );
  };
  renderAll();

  return el(
    "div",
    { class: "mockup-2pane" },
    feWindow("Item Catalog (67 Free IDs)", [
      el(
        "div",
        { class: "showcase-col" },
        el("input", { class: "fe-input", placeholder: "Search 188 vanilla + new..." }),
        el("div", { class: "showcase-row", style: "gap: 4px;" }, feBadge("ALL", "player"), feBadge("EDITED", "gold"), feBadge("NEW", "saphryn"), feBadge("SAPHRYN", "flag")),
        feButton("+ New Item (0xC0)", { variant: "gold", onClick: () => showToast("Allocated free ID 0xC0", "success") }),
        listHost,
      ),
    ]),
    feWindow("Item Inspector", [detailHost]),
  );
}
