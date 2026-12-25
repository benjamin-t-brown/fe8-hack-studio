import { el, feBadge, feButton, feWindow, showToast } from "./ui/components";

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
