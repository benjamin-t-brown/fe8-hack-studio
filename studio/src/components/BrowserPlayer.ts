/**
 * "Test in Browser": a Sacred Stones modal running the built ROM in mGBA-WASM.
 *
 * The emulator is served from /mgba/ (copied out of @thenick775/mgba-wasm by
 * vite.config.ts), never from a CDN. It uses threads, so the page must be
 * cross-origin isolated (COOP/COEP headers, also set in vite.config.ts).
 */
import type mGBA from "@thenick775/mgba-wasm";
import { api, BuildResult } from "../api";
import { el, feBadge, feButton, showModal, showToast } from "../ui/components";

type Emulator = Awaited<ReturnType<typeof mGBA>>;

/** SDL key name -> GBA button. */
const KEYS: Array<[string, string]> = [
  ["X", "A"], ["Z", "B"], ["A", "L"], ["S", "R"], ["Return", "Start"], ["Backspace", "Select"],
  ["Up", "Up"], ["Down", "Down"], ["Left", "Left"], ["Right", "Right"],
];
/** Standard Gamepad button index -> GBA button. */
const PAD: Array<[number, string]> = [
  [0, "A"], [1, "B"], [4, "L"], [5, "R"], [9, "Start"], [8, "Select"],
  [12, "Up"], [13, "Down"], [14, "Left"], [15, "Right"],
];
/**
 * Quick boot: the ROM patch (tools/build_rom.py) sends New Game to the chosen
 * chapter; these presses get from power-on through the title and intro to New Game.
 * One press per 60 frames: START for the first six and every odd one, else A.
 */
const BOOT_PRESSES = 21;
const PRESS_PERIOD = 60;
const PRESS_HOLD = 8;
/** Frames still fast-forwarded after the last press: the chapter change and title cards. */
const SETTLE_FRAMES = 600;
const BOOT_SPEED = 8;
const FAST_SPEED = 4;
const SCALES = [1, 2, 3, 4] as const;
const SCALE_KEY = "fe-hack-studio:player-scale";
const LOG_FILTER_KEY = "fe-hack-studio:player-log-filters";

type LogSeverity = "error" | "warning" | "info";
interface PlayerLog {
  severity: LogSeverity;
  text: string;
}

function classifyLog(text: string, fallback: LogSeverity = "warning"): LogSeverity {
  if (/:\s*error:/i.test(text) || /^error:/i.test(text)) return "error";
  if (/:\s*info:/i.test(text) || /^info:/i.test(text) || /wraps to \d+ lines in one bubble/i.test(text)) return "info";
  if (/:\s*warning:/i.test(text) || /^warning:/i.test(text)) return "warning";
  return fallback;
}

function loadScale(): number {
  const raw = Number(window.localStorage.getItem(SCALE_KEY));
  return (SCALES as readonly number[]).includes(raw) ? raw : 2;
}

function loadLogFilters(): Record<LogSeverity, boolean> {
  try {
    const parsed = JSON.parse(window.localStorage.getItem(LOG_FILTER_KEY) || "null") as Partial<Record<LogSeverity, boolean>> | null;
    if (parsed && typeof parsed === "object") {
      return {
        error: parsed.error ?? true,
        warning: parsed.warning ?? true,
        info: parsed.info ?? true,
      };
    }
  } catch {
    // ignore bad localStorage
  }
  return { error: true, warning: true, info: true };
}

const canvas = el("canvas", {
  class: "fe-player__canvas",
  width: "240",
  height: "160",
  tabindex: "0",
  "aria-label": "GBA screen",
});
let emulator: Promise<Emulator> | null = null;
let frameListener: (() => void) | null = null;
let frameHooked = false;

/**
 * Hook the loaded game's frames. The function is registered once: later calls
 * only re-attach it, because replacing it stops the callbacks after a reload.
 */
function hookFrames(core: Emulator): void {
  core.addCoreCallbacks(frameHooked ? {} : { videoFrameEndedCallback: () => frameListener?.() });
  frameHooked = true;
}

/** One emulator per page: it owns worker threads, so it is paused rather than recreated. */
function loadEmulator(): Promise<Emulator> {
  emulator ??= (async () => {
    if (!window.crossOriginIsolated) {
      throw new Error("The page is not cross-origin isolated; start the Studio with tools/run_studio.py");
    }
    // A full URL keeps Vite from treating this static file as a source module.
    const url = new URL("/mgba/mgba.js", window.location.origin).href;
    const create = ((await import(/* @vite-ignore */ url)) as { default: typeof mGBA }).default;
    const core = await create({ canvas });
    await core.FSInit();
    for (const [key, button] of KEYS) core.bindKey(key, button);
    core.setCoreSettings({ autoSaveStateEnable: false, restoreAutoSaveStateOnLoad: false, rewindEnable: false });
    return core;
  })().catch((error) => {
    emulator = null;
    throw error;
  });
  return emulator;
}

export interface PlayerContext {
  slug: string;
  chapters: Array<{ id: string; title: string }>;
  chapter: string | null;
  /** Save every unsaved edit; rejects if something cannot be saved. */
  savePending: () => Promise<void>;
  onChapter: (chapter: string) => void;
}

let open = false;

export function openBrowserPlayer(ctx: PlayerContext): void {
  if (open) return;
  open = true;

  let core: Emulator | null = null;
  let chapter = ctx.chapter;
  let quickBoot = false;
  let fast = false;
  let muted = false;
  let running = false;
  let busy = false;
  let closed = false;
  let bootFrame: number | null = null; // null once the quick-boot presses are done
  let padFrame = 0;
  let boots = 0;
  let scale = loadScale();
  const logFilters = loadLogFilters();
  let logs: PlayerLog[] = [];
  const padDown = new Set<string>();

  const status = el("div", { class: "fe-player__status", role: "status" }, "Saving edits…");
  const logFilterBar = el("div", { class: "showcase-row fe-player__logbar", style: "gap: 6px; flex-wrap: wrap;" });
  const warnings = el("div", { class: "fe-player__warnings" });
  const say = (text: string) => {
    status.textContent = text;
  };

  const applyScale = () => {
    canvas.style.width = `${240 * scale}px`;
    canvas.style.height = `${160 * scale}px`;
    window.localStorage.setItem(SCALE_KEY, String(scale));
    scaleButtons.forEach(({ s, btn }) => btn.classList.toggle("is-active", s === scale));
  };

  const renderLogs = () => {
    if (!logs.length) {
      logFilterBar.style.display = "none";
      logFilterBar.replaceChildren();
      warnings.replaceChildren();
      return;
    }
    logFilterBar.style.display = "flex";
    const counts = {
      error: logs.filter((l) => l.severity === "error").length,
      warning: logs.filter((l) => l.severity === "warning").length,
      info: logs.filter((l) => l.severity === "info").length,
    };
    const toggle = (sev: LogSeverity) => {
      logFilters[sev] = !logFilters[sev];
      window.localStorage.setItem(LOG_FILTER_KEY, JSON.stringify(logFilters));
      renderLogs();
    };
    logFilterBar.replaceChildren(
      el("span", { style: "font-size: 12px; opacity: 0.85;" }, "Logs:"),
      feButton(`✖ Errors (${counts.error})`, {
        variant: "danger",
        active: logFilters.error,
        onClick: () => toggle("error"),
      }),
      feButton(`▲ Warnings (${counts.warning})`, {
        variant: "gold",
        active: logFilters.warning,
        onClick: () => toggle("warning"),
      }),
      feButton(`● Notices (${counts.info})`, {
        variant: "success",
        active: logFilters.info,
        onClick: () => toggle("info"),
      }),
    );
    const shown = logs.filter((l) => logFilters[l.severity]);
    warnings.replaceChildren(
      ...(shown.length
        ? shown.map((l) =>
            el(
              "div",
              { class: `fe-player__log is-${l.severity}` },
              `${l.severity === "error" ? "✖" : l.severity === "warning" ? "▲" : "●"} ${l.text}`,
            ),
          )
        : [el("div", { style: "font-size: 12px; opacity: 0.75;" }, "All messages filtered out.")]),
    );
  };

  const applyOutput = () => {
    if (!core || !running) return;
    const booting = bootFrame !== null;
    core.setFastForwardMultiplier(booting ? BOOT_SPEED : fast ? FAST_SPEED : 1);
    core.setVolume(muted || booting ? 0 : 1);
    fastButton.classList.toggle("is-active", fast);
    fastButton.textContent = fast ? `Fast-Forward ${FAST_SPEED}× ON` : `Fast-Forward ${FAST_SPEED}×`;
    muteButton.classList.toggle("is-active", muted);
    muteButton.textContent = muted ? "Unmute" : "Mute";
  };

  const onFrame = () => {
    if (bootFrame === null || !core) return;
    const index = Math.floor(bootFrame / PRESS_PERIOD);
    const phase = bootFrame % PRESS_PERIOD;
    const button = index < 6 || index % 2 === 1 ? "Start" : "A";
    bootFrame++;
    if (index < BOOT_PRESSES) {
      if (phase === 0) core.buttonPress(button);
      else if (phase === PRESS_HOLD) core.buttonUnpress(button);
    } else if (bootFrame >= BOOT_PRESSES * PRESS_PERIOD + SETTLE_FRAMES) {
      bootFrame = null;
      applyOutput();
      say(`Running ${chapter}`);
    }
  };

  const stopMacro = () => {
    if (bootFrame === null) return;
    bootFrame = null;
    core?.buttonUnpress("A");
    core?.buttonUnpress("Start");
  };

  const startMacro = () => {
    stopMacro();
    bootFrame = quickBoot ? 0 : null;
    applyOutput();
    say(quickBoot ? `Quick-booting ${chapter}…` : "Running from power-on");
    canvas.focus();
  };

  const run = async (romUrl: string) => {
    const response = await fetch(romUrl, { cache: "no-store" });
    if (!response.ok) throw new Error(`Cannot download the ROM (HTTP ${response.status})`);
    const rom = new File([await response.arrayBuffer()], "MyHack.gba");
    say("Starting mGBA…");
    core = await loadEmulator();
    if (closed) return;
    if (running) core.quitGame();
    running = false;
    await new Promise<void>((resolve) => core!.uploadRom(rom, () => resolve()));
    if (closed) return;
    const paths = core.filePaths();
    // A fresh save for every boot keeps the title menu, and so the quick boot, predictable.
    const save = `${paths.savePath}/playtest-${Date.now()}-${boots++}.sav`;
    if (!core.loadGame(`${paths.gamePath}/MyHack.gba`, save)) throw new Error("mGBA could not load the ROM");
    running = true;
    frameListener = onFrame;
    hookFrames(core);
    core.toggleInput(true);
    core.resumeGame();
    startMacro();
  };

  /** Save, rebuild for the selected chapter and boot the result. */
  const rebuild = async () => {
    if (busy) return;
    busy = true;
    rebuildButton.disabled = true;
    stopMacro();
    logs = [];
    renderLogs();
    try {
      say("Saving edits…");
      await ctx.savePending();
      say("Building MyHack.gba…");
      const result: BuildResult = await api.build(ctx.slug, chapter, true);
      if (closed) return;
      quickBoot = result.quickBoot !== null;
      logs = [
        ...(result.errors ?? []).map((e): PlayerLog => ({ severity: "error", text: e })),
        ...result.warnings.map((w): PlayerLog => ({ severity: classifyLog(w, "warning"), text: w })),
      ];
      renderLogs();
      await run(result.romUrl);
      if (!closed) showToast(`Built MyHack.gba in ${result.elapsedMs} ms`, "success");
    } catch (error) {
      const msg = error instanceof Error ? error.message : String(error);
      say(`Failed: ${msg}`);
      logs = msg
        .split("\n")
        .filter((line) => line.trim().length > 0)
        .map((line): PlayerLog => ({ severity: classifyLog(line, "error"), text: line }));
      renderLogs();
    } finally {
      busy = false;
      rebuildButton.disabled = false;
    }
  };

  const fastButton = feButton(`Fast-Forward ${FAST_SPEED}×`, {
    variant: "saphryn",
    onClick: () => {
      fast = !fast;
      applyOutput();
      canvas.focus();
    },
  });
  const muteButton = feButton("Mute", {
    onClick: () => {
      muted = !muted;
      applyOutput();
      canvas.focus();
    },
  });
  const resetButton = feButton("Reset", {
    onClick: () => {
      if (!core || !running || busy) return;
      core.quickReload();
      startMacro();
    },
  });
  const rebuildButton = feButton("Rebuild & Reload", { variant: "gold", onClick: () => void rebuild() });
  const scaleButtons = SCALES.map((s) => ({
    s,
    btn: feButton(`${s}×`, {
      variant: "icon",
      active: s === scale,
      title: `Render at ${240 * s}×${160 * s}`,
      onClick: () => {
        scale = s;
        applyScale();
        canvas.focus();
      },
    }),
  }));
  applyScale();

  const picker = el(
    "select",
    { class: "fe-select", "aria-label": "Chapter to boot" },
    ...ctx.chapters.map((c) => el("option", { value: c.id }, c.title ? `${c.id} — ${c.title}` : c.id)),
  );
  picker.value = chapter ?? "";
  picker.addEventListener("change", () => {
    chapter = picker.value;
    ctx.onChapter(chapter);
    void rebuild();
  });

  const pollPad = () => {
    padFrame = window.requestAnimationFrame(pollPad);
    if (!core || !running || bootFrame !== null) return;
    const pads = navigator.getGamepads().filter((p): p is Gamepad => p !== null);
    for (const [index, button] of PAD) {
      const down = pads.some((p) => p.buttons[index]?.pressed);
      if (down === padDown.has(button)) continue;
      if (down) {
        padDown.add(button);
        core.buttonPress(button);
      } else {
        padDown.delete(button);
        core.buttonUnpress(button);
      }
    }
  };

  showModal(
    "Test in Browser — mGBA",
    [
      el(
        "div",
        { class: "fe-player" },
        ctx.chapters.length ? picker : feBadge("NO CHAPTERS — BOOTS FROM NEW GAME", "flag"),
        el("div", { class: "fe-player__screen" }, canvas),
        status,
        logFilterBar,
        warnings,
        el(
          "div",
          { class: "showcase-row", style: "gap: 8px; flex-wrap: wrap; align-items: center;" },
          fastButton,
          muteButton,
          resetButton,
          rebuildButton,
          el("span", { style: "margin-left: auto; font-size: 12px; opacity: 0.85;" }, "Size:"),
          ...scaleButtons.map((x) => x.btn),
        ),
        el(
          "div",
          { class: "fe-player__keys" },
          "Keys: arrows move • X = A • Z = B • A = L • S = R • Enter = Start • Backspace = Select • gamepads work too",
        ),
      ),
    ],
    () => {
      open = false;
      closed = true;
      window.cancelAnimationFrame(padFrame);
      stopMacro();
      if (core && running) {
        core.toggleInput(false); // give the keyboard back to the editors
        core.quitGame();
      }
      running = false;
      frameListener = null;
    },
  );
  pollPad();
  void rebuild();
}
