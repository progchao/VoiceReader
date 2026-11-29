// Floating card and ball window presentation, gestures and animation.
let compactLayout;
let compactShownLine;
let compactLineTimer;
let compactPlaybackId;
const compactMeasure = document.createElement("canvas").getContext("2d");
const compactGraphemes = typeof Intl.Segmenter === "function"
  ? new Intl.Segmenter("zh-CN", { granularity: "grapheme" }) : null;
const compactText = document.getElementById("compactText");
const compactLines = document.getElementById("compactLines");
const compactTextWave = document.getElementById("compactTextWave");
const compactClear = document.getElementById("compactClear");
const desktopPet = document.getElementById("desktopPet");
const petScene = desktopPet.querySelector(".pet-scene");
const petCore = document.getElementById("petCore");
const petActions = document.getElementById("petActions");
const petWaveform = petCore.querySelector(".waveform");
const petPlay = document.getElementById("petPlay");
const petReplay = document.getElementById("petReplay");
const petImport = document.getElementById("petImport");
let petPlaybackActivity = 0;
let petAudibleJob;
let petPlaybackPollTimer;
let petPlaybackPollGeneration = 0;
let petRestoring = false;
const windowReturnHint = document.getElementById("windowReturnHint");
let windowReturnHintTimer;

function switchReadingWindow(action, event) {
  const button = event.currentTarget.getBoundingClientRect();
  notifyNative(action, event.detail ? { x: event.clientX, y: event.clientY } : {
    x: button.left + button.width / 2,
    y: button.top + button.height / 2,
  });
}

function showWindowReturnHint(show) {
  clearTimeout(windowReturnHintTimer);
  windowReturnHint.hidden = !show;
  if (show) {
    windowReturnHintTimer = setTimeout(() => { windowReturnHint.hidden = true; }, 2_000);
  }
}

function setDesktopCardMode(compact) {
  if (!compact) clearTimeout(compactLineTimer);
  petPlaybackPollGeneration++;
  clearTimeout(petPlaybackPollTimer);
  document.body.classList.remove("desktop-pet");
  desktopPet.hidden = true;
  document.body.classList.toggle("desktop-card", compact);
  document.getElementById("btnDesktopCard").hidden = !nativeApp || compact;
  document.getElementById("btnDesktopPet").hidden = !nativeApp || compact;
  showWindowReturnHint(Boolean(nativeApp) && !compact);
  window.scrollTo(0, 0);
  if (latestStatus) renderStatus(latestStatus);
  if (compact) closeFeaturePanel(false);
}

function setDesktopPetMode(edge, opensRight) {
  clearTimeout(compactLineTimer);
  showWindowReturnHint(false);
  document.body.classList.remove("desktop-card");
  document.body.classList.add("desktop-pet");
  desktopPet.classList.remove("is-dragging");
  setDesktopPetPlacement(edge, opensRight);
  desktopPet.hidden = false;
  petPlaybackActivity = latestStatus?.playback_activity ?? 0;
  petAudibleJob = latestStatus?.last_audible_job ?? null;
  setDesktopPetAppearance(false, false);
  closeFeaturePanel(false);
  window.scrollTo(0, 0);
  if (latestStatus) renderStatus(latestStatus);
  pollDesktopPetPlayback(++petPlaybackPollGeneration);
}

function reportDesktopPetPlayback(data) {
  if (!(data.playback_activity > petPlaybackActivity)) return;
  petPlaybackActivity = data.playback_activity;
  const first = data.last_audible_job != null && data.last_audible_job !== petAudibleJob;
  petAudibleJob = data.last_audible_job;
  notifyNative("desktopPetReadingStarted", first);
}

async function pollDesktopPetPlayback(generation) {
  try {
    const status = await api("/api/playback-activity");
    if (generation === petPlaybackPollGeneration && !desktopPet.hidden) reportDesktopPetPlayback(status);
  } catch {}
  if (generation === petPlaybackPollGeneration && !desktopPet.hidden) {
    petPlaybackPollTimer = setTimeout(() => pollDesktopPetPlayback(generation), 160);
  }
}

function setDesktopPetPlacement(edge, opensRight) {
  desktopPet.dataset.edge = edge;
  desktopPet.classList.toggle("opens-right", opensRight);
}

function setDesktopPetDragging() {
  desktopPet.classList.add("is-dragging");
  petScene.getAnimations().forEach(animation => animation.cancel());
  petCore.querySelector(".pet-face").getAnimations()
    .find(animation => animation.id === "pet-hover")?.cancel();
  setDesktopPetAppearance(false, false);
  setDesktopPetPlacement("floating", false);
}

function finishDesktopPetDrag(edge, opensRight, dx, dy) {
  setDesktopPetPlacement(edge, opensRight);
  getComputedStyle(petScene).transform;
  desktopPet.classList.remove("is-dragging");
  if (reduceMotion.matches || (!dx && !dy)) return;
  petScene.animate([
    { translate: "0px 0px" },
    { translate: `${dx}px ${dy}px`, offset: .4 },
    { translate: "0px 0px" },
  ], { duration: 210, easing: "ease-out" });
}

function setDesktopPetAppearance(tucked, controlsVisible) {
  desktopPet.classList.toggle("is-tucked", tucked);
  desktopPet.classList.toggle("shows-actions", controlsVisible);
  petActions.inert = !controlsVisible;
}

function playPetClickFeedback(button) {
  if (reduceMotion.matches) return;
  button.querySelector(".pet-face").getAnimations()
    .find(animation => animation.id === "pet-hover")?.cancel();
  button.getAnimations().filter(animation => ["pet-click", "pet-reading"].includes(animation.id))
    .forEach(animation => animation.cancel());
  const tint = getComputedStyle(button).filter;
  const base = tint === "none" ? "" : tint;
  const animation = button.animate([
    { scale: "1", filter: `${base} blur(0px)` },
    { scale: "1.08", filter: `${base} blur(.8px)`, offset: .38 },
    { scale: "1", filter: `${base} blur(0px)` },
  ], { duration: 180, easing: "ease-in-out" });
  animation.id = "pet-click";
  return animation;
}

function playDesktopPetReadingBounce() {
  if (reduceMotion.matches || petRestoring) return;
  petCore.querySelector(".pet-face").getAnimations()
    .find(animation => animation.id === "pet-hover")?.cancel();
  petCore.getAnimations().filter(animation => ["pet-click", "pet-reading"].includes(animation.id))
    .forEach(animation => animation.cancel());
  const overshoot = 1 / 6;
  const animation = petCore.animate([
    { scale: "1", offset: 0 },
    { scale: ".2", offset: .16 },
    { scale: String(1 + overshoot), offset: .36 },
    { scale: String(1 - overshoot / 2), offset: .49 },
    { scale: String(1 + overshoot / 2), offset: .62 },
    { scale: String(1 - overshoot / 4), offset: .73 },
    { scale: String(1 + overshoot / 4), offset: .85 },
    { scale: "1", offset: 1 },
  ], { duration: 800, easing: "linear" });
  animation.id = "pet-reading";
}

async function returnFromDesktopPet() {
  if (petRestoring) return;
  petRestoring = true;
  try {
    const feedback = petCore.getAnimations().find(animation => animation.id === "pet-click");
    if (feedback) await feedback.finished.catch(() => {});
    notifyNative("restoreFromDesktopPet");
  } finally {
    petRestoring = false;
  }
}

petCore.addEventListener("click", event => {
  playPetClickFeedback(petCore);
  if (event.detail === 0) returnFromDesktopPet();
});
petCore.addEventListener("dblclick", returnFromDesktopPet);

for (const button of [petCore, petPlay, petReplay, petImport]) {
  const face = button.querySelector(".pet-face");
  button.addEventListener("pointerenter", event => {
    if (event.pointerType !== "mouse" || button.disabled || reduceMotion.matches ||
        desktopPet.classList.contains("is-dragging") ||
        button.getAnimations().some(animation => ["pet-click", "pet-reading"].includes(animation.id)) ||
        face.getAnimations().some(animation => animation.id === "pet-hover")) return;
    const hover = face.animate([
      { scale: "1" }, { scale: ".875", offset: .38 }, { scale: "1" },
    ], { duration: 300, easing: "ease-in-out" });
    hover.id = "pet-hover";
  });
  if (button !== petCore) button.addEventListener("click", () => playPetClickFeedback(button));
}

document.querySelector(".app-shell").addEventListener("dblclick", event => {
  if (document.body.classList.contains("desktop-card") && !event.target.closest("button")) {
    notifyNative("showMainWindow");
  }
});
compactText.addEventListener("keydown", event => {
  if (event.key !== "Enter") return;
  event.preventDefault();
  notifyNative("showMainWindow");
});
compactClear.addEventListener("click", async () => {
  const documentId = latestStatus?.document_id;
  if (!documentId || compactClear.disabled) return;
  compactClear.disabled = true;
  compactClear.title = "清空朗读区";
  try {
    renderStatus(await requestReadingChange("/api/document/clear", { document_id: documentId, advance_queue: true }));
  } catch {
    compactClear.title = "清空失败，请重试";
  } finally {
    compactClear.disabled = false;
  }
});
// The reading card follows the current audio segment.
function wrapCompactLines(text, width) {
  const lines = [];
  for (const paragraph of text.split(/\r?\n/)) {
    const chars = compactGraphemes
      ? Array.from(compactGraphemes.segment(paragraph), part => part.segment)
      : Array.from(paragraph);
    let line = "";
    for (const char of chars) {
      if (line && compactMeasure.measureText(line + char).width > width + .05) {
        lines.push(line.trimEnd());
        line = "";
      }
      if (line || char.trim()) line += char;
    }
    if (line.trim()) lines.push(line.trimEnd());
  }
  return lines;
}

function drawCompactLine(layout, line, preview) {
  const shown = compactShownLine;
  if (shown?.layout === layout && shown.line === line && shown.preview === preview) return;
  const advance = !preview && !shown?.preview && shown?.layout === layout && line === shown.line + 1;
  const crossChunk = !preview && shown && !shown.preview &&
    shown.layout.documentId === layout.documentId && layout.chunk === shown.layout.chunk + 1 &&
    shown.line === shown.layout.lines.length - 1 && line === 0;
  compactShownLine = { layout, line, preview };

  const current = layout.before.length + line;
  const nearby = preview ? layout.nearby.slice(current, current + 2) : [
    layout.nearby[current - 2], layout.nearby[current - 1],
    layout.nearby[current], layout.nearby[current + 1],
  ];
  compactText.classList.toggle("is-following", !preview);
  compactLines.getAnimations().forEach(animation => animation.cancel());
  const rows = nearby.map((text, index) => {
    const row = document.createElement("div");
    row.className = "compact-line";
    row.classList.toggle("is-current", !preview && index === 2);
    row.textContent = text || "";
    return row;
  });
  compactLines.replaceChildren(...rows);
  if (!(advance || crossChunk) || reduceMotion.matches) return;
  const motion = { duration: 155, easing: "cubic-bezier(.24,.72,.31,1)" };
  compactLines.animate([{ transform: "translateY(-1.5em)" }, { transform: "translateY(-3em)" }], motion);
  rows[1].animate([{ opacity: 1 }, { opacity: .44 }], motion);
  rows[2].animate([{ opacity: .44 }, { opacity: 1 }], motion);
}

function renderCompactText(data) {
  clearTimeout(compactLineTimer);
  updateWaveform(compactTextWave, data);
  if (!data.text) {
    compactLayout = compactShownLine = null;
    compactPlaybackId = undefined;
    compactLines.replaceChildren();
    compactText.classList.remove("is-following");
    return;
  }
  const chunks = data.chunks?.length ? data.chunks : [data.text];
  const chunk = Math.max(0, Math.min(data.current_idx ?? 0, chunks.length - 1));
  const parts = [chunks[chunk - 1] || "", chunks[chunk], chunks[chunk + 1] || ""];
  const width = compactText.clientWidth;
  const style = getComputedStyle(compactText);
  const font = [style.fontWeight, style.fontSize, style.fontFamily].join(" ");
  const signature = JSON.stringify([data.document_id, chunk, parts, width, font]);
  if (compactLayout?.signature !== signature) {
    compactMeasure.font = font;
    const [prev, lines, after] = parts.map(text => wrapCompactLines(text, width));
    const before = prev.slice(-2);
    const weights = lines.map(text => Array.from(text.replace(/\s/gu, "")).length);
    let total = 0;
    const ends = weights.map(weight => (total += weight));
    compactLayout = {
      signature, documentId: data.document_id, chunk, before, lines, ends, total,
      nearby: [...before, ...lines, ...after.slice(0, 1)],
    };
  }

  const layout = compactLayout;
  const playback = data.playback;
  if (!layout.lines.length) {
    compactLines.replaceChildren();
    return;
  }
  if (!playback?.duration) {
    const preview = data.state === "idle" && !data.completed && chunk === 0;
    const line = data.completed ? layout.lines.length - 1
      : compactShownLine?.layout === layout ? compactShownLine.line : 0;
    drawCompactLine(layout, line, preview);
    return;
  }

  // The player reports segment duration and elapsed time, so estimate line boundaries by text length.
  const playing = data.state === "playing";
  const started = performance.now();
  function follow() {
    const elapsed = playback.elapsed + (playing ? (performance.now() - started) / 1000 : 0);
    const progress = elapsed / playback.duration * layout.total;
    const next = layout.ends.findIndex(end => end > progress);
    const alreadyShown = playback.id === compactPlaybackId && compactShownLine?.layout === layout
      ? compactShownLine.line : 0;
    const line = Math.max(alreadyShown, next < 0 ? layout.lines.length - 1 : next);
    compactPlaybackId = playback.id;
    drawCompactLine(layout, line, false);
    if (playing && line < layout.lines.length - 1) {
      const boundary = layout.ends[line] / layout.total * playback.duration;
      compactLineTimer = setTimeout(follow, Math.max(16, (boundary - elapsed) * 1000 + 1));
    }
  }
  follow();
}
