let currentState = "idle";
let lastDocSignature = "";
let lastHistorySignature;
let lastActiveChunk = -1;
let latestStatus;
const pendingSettings = new Set();
let lastQueueSignature;
const IMPORT_FEEDBACK_MS = 30_000;
let importFeedbackTimer;
let lastClipboardImportAt = 0;
let tickerAnimation;
let tickerPlaybackId;
const mainWaveform = document.getElementById("waveform");
const compactWave = document.getElementById("compactWave");
const compactWaveform = compactWave.querySelector(".waveform");
const WAVE_COLUMNS = 9;
const WAVE_PERIOD_MS = 3500;
const WAVE_SPAN = WAVE_COLUMNS + 2;
const WAVE_CENTER = (WAVE_COLUMNS - 1) / 2;
const waveTracks = [];
let waveAnimations = [];
let waveSettling = false;

function waveAmplitude(position, progress) {
  const crest = WAVE_CENTER - WAVE_SPAN * progress;
  const distance = Math.abs(position - crest);
  const nearest = Math.min(distance, Math.abs(WAVE_SPAN - distance));
  return .2 + .8 * Math.exp(-.5 * (nearest / 1.9) ** 2);
}

for (const waveform of [mainWaveform, compactWaveform]) {
  for (let position = 0; position < WAVE_COLUMNS; position++) {
    const column = document.createElement("span");
    column.className = "wave-column";
    column.style.setProperty("--rest-amplitude", waveAmplitude(position, 0));
    waveform.append(column);
    waveTracks.push({ column, position });
  }
}

function updateWaveform(waveform, data) {
  waveform.classList.toggle("has-text", Boolean(data.text));
  waveform.classList.toggle("has-error", Boolean(data.reading_error));
}

function resetWaterMotion() {
  for (const animation of waveAnimations) animation.cancel();
  waveAnimations = [];
  waveSettling = false;
}

function syncWaterMotion(data) {
  if (reduceMotion.matches) {
    resetWaterMotion();
    return;
  }
  if (data.text && data.state === "playing") {
    if (waveSettling) {
      waveSettling = false;
      for (const animation of waveAnimations) {
        animation.effect.updateTiming({ iterations: Infinity });
      }
    } else if (!waveAnimations.length) {
      const startTime = document.timeline.currentTime;
      waveAnimations = waveTracks.map(({ column, position }) => {
        const frames = Array.from({ length: 65 }, (_, index) => ({
          transform: `scaleY(${waveAmplitude(position, index / 64)})`,
        }));
        const animation = column.animate(frames, { duration: WAVE_PERIOD_MS, iterations: Infinity });
        if (startTime !== null) animation.startTime = startTime;
        return animation;
      });
    }
    return;
  }
  if (!waveAnimations.length || waveSettling || data.state === "generating") return;

  const iterations = Math.ceil((waveAnimations[0].currentTime ?? 0) / WAVE_PERIOD_MS);
  if (!iterations) {
    resetWaterMotion();
    return;
  }
  waveSettling = true;
  const settling = waveAnimations;
  for (const animation of settling) animation.effect.updateTiming({ iterations });
  Promise.allSettled(settling.map(animation => animation.finished)).then(() => {
    if (waveSettling && waveAnimations === settling) resetWaterMotion();
  });
}

const tickerViewport = document.getElementById("tickerViewport");
const tickerText = document.getElementById("tickerText");
const importButton = document.getElementById("btnImportPaste");
const clearCurrentButton = document.getElementById("btnClearCurrent");
const nativeApp = window.webkit?.messageHandlers?.nativeApp;

function notifyNative(action, value) {
  nativeApp?.postMessage({ action, value });
}

function setDesktopCardMode(compact) {
  document.body.classList.toggle("desktop-card", compact);
  document.getElementById("btnDesktopCard").hidden = !nativeApp || compact;
  window.scrollTo(0, 0);
  if (!compact) {
    resetTickerAnimation();
  }
  if (latestStatus) renderStatus(latestStatus);
  if (compact) closeFeaturePanel(false);
}

compactWave.addEventListener("dblclick", () => notifyNative("showMainWindow"));
compactWave.addEventListener("click", event => {
  if (event.detail === 0) notifyNative("showMainWindow");
});
setDesktopCardMode(false);

async function api(path, method = "GET", body = null) {
  const opts = { method, headers: { "Content-Type": "application/json" } };
  if (body !== null) opts.body = JSON.stringify(body);
  const res = await fetch(path, opts);
  if (!res.ok) throw new Error(`VoiceReader request failed (${res.status})`);
  return res.json();
}

const featureDock = document.getElementById("featureDock");
const featureNavigation = featureDock.querySelector(".feature-nav");
const connectionPanel = document.getElementById("aiConnections");
const promptPanel = document.getElementById("connectionPromptPanel");
const speechPanel = document.getElementById("speechPanel");
const audioStoragePanel = document.getElementById("audioStorage");
const audioStorageList = document.getElementById("audioStorageFiles");
const audioStorageFeedback = document.getElementById("audioStorageFeedback");
const clearAudioStorage = document.getElementById("clearAudioStorage");
let audioStorageSnapshot = "";
let audioStorageRequest = 0;
let deletingAudio = false;
const speechButton = document.getElementById("showSpeechPanel");
const speechRequirement = document.getElementById("speechRequirement");
const speechSelect = document.getElementById("voiceSelect");
let speechInventory;
let speechPanelSession = 0;
const updatedVoices = new Set();
let speechOptionsKey;
const featurePanels = [connectionPanel, promptPanel, audioStoragePanel, speechPanel];
const integrationList = document.getElementById("integrationList");
const integrationPrompt = document.getElementById("integrationPrompt");
const integrationHelp = document.getElementById("integrationHelp");
const integrationFeedback = document.getElementById("integrationFeedback");
const copyIntegrationPrompt = document.getElementById("copyIntegrationPrompt");
let integrationData = { integrations: [] };
let integrationBusy = false;
let integrationRequest = 0;

let activeFeatureButton = null;
let activeFeaturePanel = null;
let copyFeedbackTimer;

const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
reduceMotion.addEventListener("change", () => {
  if (latestStatus) syncWaterMotion(latestStatus);
});

function syncFeatureBackdrop() {
  document.body.classList.toggle("feature-panel-open", featurePanels.some(panel => !panel.hidden));
}

function hideFeaturePanel(panel) {
  panel.hidden = true;
  panel.inert = false;
  panel.classList.remove("is-closing");
  syncFeatureBackdrop();
}

function closeFeaturePanel(animate = true) {
  if (!activeFeaturePanel) return;
  const panel = activeFeaturePanel;
  activeFeatureButton.setAttribute("aria-expanded", "false");
  activeFeaturePanel = activeFeatureButton = null;
  if (panel === speechPanel) {
    speechPanelSession++;
    updatedVoices.clear();
    for (const provider of speechPanel.querySelectorAll("[data-online-provider]")) {
      setOnlineProviderExpanded(provider, false);
    }
    for (const input of speechPanel.querySelectorAll(".website-voice-token input")) input.value = "";
    renderSpeechCatalog();
  }
  if (!animate || reduceMotion.matches) {
    hideFeaturePanel(panel);
    return;
  }
  panel.inert = true;
  panel.classList.add("is-closing");
}

for (const panel of featurePanels) {
  for (const eventName of ["animationend", "animationcancel"]) {
    panel.addEventListener(eventName, event => {
      if (event.target === panel && event.animationName === "close-feature-panel"
          && panel.classList.contains("is-closing")) hideFeaturePanel(panel);
    });
  }
}

function speechPanelLocked() {
  return latestStatus?.config.authorized_voices.length === 0 &&
    !document.body.classList.contains("desktop-card");
}

function remindSpeechRequired() {
  for (const animation of speechRequirement.getAnimations()) animation.cancel();
  const keyframes = reduceMotion.matches
    ? [{ opacity: 1 }, { opacity: 0.65 }, { opacity: 1 }]
    : [0, -4, 4, -3, 3, 0].map(offset => ({ transform: `translateX(${offset}px)` }));
  speechRequirement.animate(keyframes, { duration: 300, easing: "ease-out" });
}

function openFeaturePanel(button) {
  closeFeaturePanel(false);
  activeFeatureButton = button;
  activeFeaturePanel = document.getElementById(button.getAttribute("aria-controls"));
  for (const panel of featurePanels) {
    if (panel !== activeFeaturePanel && panel.classList.contains("is-closing")) hideFeaturePanel(panel);
  }
  activeFeaturePanel.classList.remove("is-closing");
  activeFeaturePanel.inert = false;
  activeFeaturePanel.hidden = false;
  syncFeatureBackdrop();
  button.setAttribute("aria-expanded", "true");
  activeFeaturePanel.focus({ preventScroll: true });
  if (activeFeaturePanel === speechPanel) refreshSpeechInventory();
  else if (activeFeaturePanel === audioStoragePanel) refreshAudioStorage();
  else refreshIntegrations();
}

featureNavigation.addEventListener("click", event => {
  const button = event.target.closest("button[aria-controls]");
  if (!button) return;
  if (button === activeFeatureButton) closeFeaturePanel();
  else openFeaturePanel(button);
});

document.getElementById("openSpeechSettings").hidden = !nativeApp;
document.getElementById("openSpeechSettings").addEventListener("click", () => notifyNative("openSpeechSettings"));
document.getElementById("refreshSystemVoices").addEventListener("click", () => refreshSpeechInventory(true));
speechSelect.addEventListener("change", async () => {
  try {
    renderStatus(await api("/api/speech/select", "POST", { id: speechSelect.value }));
  } catch {
    speechSelect.value = latestStatus.selected_voice;
  }
});

function formatStorageBytes(bytes) {
  if (bytes >= 1024 ** 2) return `${(bytes / 1024 ** 2).toFixed(1)} MiB`;
  if (bytes >= 1024) return `${(bytes / 1024).toFixed(1)} KiB`;
  return `${bytes} B`;
}

const audioStorageDate = new Intl.DateTimeFormat("zh-CN", {
  month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit",
});

function renderAudioStorage(data) {
  clearAudioStorage.disabled = deletingAudio || !data.files.length;
  document.getElementById("audioStorageSummary").textContent = data.files.length
    ? `${data.files.length} 个音频 · 占用 ${formatStorageBytes(data.total_bytes)}`
    : "暂无音频缓存";
  document.getElementById("audioStorageLimit").textContent =
    `最多保留 ${data.max_files} 个文件，容量上限 ${formatStorageBytes(data.max_bytes)}。自动清理最久未使用的音频。新朗读仅缓存在线语音，清空时同步移除对应历史。本机语音的历史会保留。`;
  const snapshot = JSON.stringify(data.files);
  if (audioStorageSnapshot === snapshot) return;
  audioStorageSnapshot = snapshot;
  const rows = data.files.map(file => {
    const row = document.createElement("li");
    const name = document.createElement("span");
    name.className = "audio-storage-name";
    name.textContent = file.name;
    const details = document.createElement("small");
    details.textContent = `${formatStorageBytes(file.bytes)} · 最近使用 ${audioStorageDate.format(file.last_used_ms)}`;
    const button = document.createElement("button");
    button.type = "button";
    button.className = "mac-btn subtle-btn sm";
    button.textContent = "删除";
    button.setAttribute("aria-label", `删除 ${file.name}`);
    button.addEventListener("click", () => deleteStoredAudio({ name: file.name }));
    row.append(name, details, button);
    return row;
  });
  audioStorageList.replaceChildren(...rows);
}

function showAudioStorageFeedback(message) {
  audioStorageFeedback.hidden = !message;
  audioStorageFeedback.textContent = message;
}

async function refreshAudioStorage() {
  if (deletingAudio) return;
  const request = ++audioStorageRequest;
  try {
    const data = await api("/api/audio-storage");
    if (request === audioStorageRequest) renderAudioStorage(data);
  } catch {
    if (request === audioStorageRequest) showAudioStorageFeedback("暂时无法读取音频缓存。");
  }
}

async function deleteStoredAudio(selection) {
  if (deletingAudio) return;
  deletingAudio = true;
  audioStorageRequest++;
  clearAudioStorage.disabled = true;
  audioStorageList.inert = true;
  try {
    const data = await api("/api/audio-storage/delete", "POST", selection);
    deletingAudio = false;
    renderAudioStorage(data);
    renderStatus(await api("/api/status"));
    const failed = data.failed_count ? `还有 ${data.failed_count} 个文件无法删除。` : "";
    showAudioStorageFeedback(`已删除 ${data.deleted_count} 个音频，释放 ${formatStorageBytes(data.deleted_bytes)}。${failed}`);
  } catch {
    showAudioStorageFeedback("删除失败，请重试。");
  } finally {
    deletingAudio = false;
    audioStorageList.inert = false;
    refreshAudioStorage();
  }
}

clearAudioStorage.addEventListener("click", () => deleteStoredAudio({ all: true }));

function renderVoiceOptions(data) {
  const key = JSON.stringify(data.voices.map(voice => [voice.id, voice.name]));
  if (key !== speechOptionsKey) {
    const options = data.voices.map(voice => new Option(voice.name, voice.id));
    speechSelect.replaceChildren(...(options.length ? options : [new Option("无", "")]));
    speechOptionsKey = key;
  }
  speechSelect.value = data.selected_voice;
  speechSelect.disabled = !data.voices.length;
}

function renderSpeechCatalog() {
  if (!speechInventory) return;
  const approved = new Set(latestStatus.config.authorized_voices);
  const selected = latestStatus.selected_voice;
  const focused = speechPanel.contains(document.activeElement) ? document.activeElement.dataset.voiceId : undefined;
  const sources = [
    ["system", document.getElementById("systemVoiceList"), "未读取到本机系统音色。请检查系统设置后刷新。"],
    ["piper", document.getElementById("downloadedVoiceList"), "尚未导入本机语音包。"],
    ...[...speechPanel.querySelectorAll("[data-online-provider]")].map(source =>
      [source.dataset.onlineProvider, source.querySelector("[data-online-voices]"), "点击「搜寻音色」获取目录。"]),
  ];
  for (const [provider, group, emptyText] of sources) {
    const source = group.closest("[data-online-provider]");
    const online = Boolean(source);
    const catalog = speechInventory.filter(item => item.provider === provider);
    if (online) {
      const grantedCount = [...approved].filter(id => id.startsWith(`${provider}:`)).length;
      source.querySelector(".speech-provider-authorized").textContent = `已授权: ${grantedCount}`;
      source.querySelector(".speech-provider-count").textContent = `${catalog.filter(voice => voice.listed !== false).length} 个音色`;
    }
    const list = document.createElement("ul");
    list.className = "speech-voice-list";
    for (const voice of catalog) {
      const allowed = approved.has(voice.id);
      const row = document.createElement("li");
      const label = document.createElement("span");
      label.textContent = voice.locale ? `${voice.name} · ${voice.locale}` : voice.name;
      const state = document.createElement("small");
      state.className = allowed ? "speech-voice-authorized" : "";
      const piperUnavailable = provider === "piper" && allowed && !voice.available;
      state.textContent = piperUnavailable ? "已授权" : voice.listed === false && online ? "已授权 · 已下架"
        : !voice.available && allowed ? "已授权 · 不可用" : !voice.available ? "不可用"
        : allowed && (online || voice.id !== selected) ? "已授权" : allowed ? "使用中" : "未授权";
      const status = document.createElement("span");
      status.className = "speech-voice-state";
      if (online && allowed && updatedVoices.has(voice.id)) {
        const update = document.createElement("small");
        update.className = "speech-voice-update";
        update.textContent = "有更新，继续使用";
        status.appendChild(update);
      }
      status.appendChild(state);
      if (piperUnavailable) {
        const unavailable = document.createElement("small");
        unavailable.className = "speech-voice-update";
        unavailable.textContent = "无法使用";
        status.appendChild(unavailable);
      }
      const button = document.createElement("button");
      button.type = "button";
      button.className = "mac-btn subtle-btn sm";
      button.dataset.voiceId = voice.id;
      button.disabled = !voice.available && !allowed;
      button.textContent = allowed ? "取消授权" : "授权使用";
      button.setAttribute("aria-label", `${button.textContent} ${voice.name}`);
      if (online && !allowed) {
        button.title = "使用在线音色时，待朗读文本会发送给对应服务。";
        button.setAttribute("aria-description", button.title);
      }
      button.addEventListener("click", () => changeVoiceAuthorization(voice, !allowed, button));
      row.append(label, status, button);
      list.appendChild(row);
    }
    if (list.children.length) {
      group.replaceChildren(list);
    } else {
      const empty = document.createElement("p");
      empty.className = "meta-hint";
      empty.textContent = emptyText;
      group.replaceChildren(empty);
    }
  }
  if (focused !== undefined) {
    [...speechPanel.querySelectorAll("button")].find(button => button.dataset.voiceId === focused)?.focus();
  }
}

for (const button of speechPanel.querySelectorAll("[data-speech-source]")) {
  button.addEventListener("click", () => {
    for (const option of speechPanel.querySelectorAll("[data-speech-source]")) {
      option.setAttribute("aria-pressed", String(option === button));
    }
    for (const section of speechPanel.querySelectorAll("[data-speech-section]")) {
      section.hidden = section.dataset.speechSection !== button.dataset.speechSource;
    }
    if (button.dataset.speechSource === "piper") refreshPiperState();
  });
}

const speechFeedback = document.getElementById("speechStatus");
const importVoiceButton = document.getElementById("importVoicePack");
const piperTab = speechPanel.querySelector('[data-speech-section="piper"]');
const piperToggle = document.getElementById("piperToggle");
const piperActions = document.getElementById("piperEngineActions");
const downloadPiper = piperActions.querySelector("[data-speech-help]");
const enablePiper = document.getElementById("enablePiper");
const disablePiper = document.getElementById("disablePiper");
let piperEngine;
let importingVoice = false;
let piperRequest = 0;

function setPiperExpanded(expanded) {
  piperToggle.setAttribute("aria-expanded", String(expanded));
  piperActions.hidden = !expanded;
}

function refreshPiperImportButton() {
  importVoiceButton.disabled = !nativeApp || importingVoice || !piperEngine?.installed || !piperEngine.enabled;
}

function renderPiperState(state) {
  const ready = state.installed && state.enabled;
  if (!piperEngine || (ready && (!piperEngine.installed || !piperEngine.enabled))) setPiperExpanded(!ready);
  piperEngine = state;
  document.getElementById("piperEngineState").textContent = ready ? "已安装" : state.installed ? "已停用" : "未安装";
  downloadPiper.hidden = state.installed;
  document.getElementById("piperInstallHelp").hidden = state.installed;
  enablePiper.hidden = ready || !state.installed;
  disablePiper.hidden = !ready;
  refreshPiperImportButton();
}

async function refreshPiperState() {
  const request = ++piperRequest;
  try {
    const state = await api("/api/speech/piper");
    if (request !== piperRequest) return;
    const changed = state.installed !== piperEngine?.installed || state.enabled !== piperEngine?.enabled;
    renderPiperState(state);
    if (changed) await refreshSpeechInventory(true);
  } catch {}
}

async function changePiperInstallation(enabled, button) {
  button.disabled = true;
  const request = ++piperRequest;
  try {
    const state = await api("/api/speech/piper", "POST", { enabled });
    if (request === piperRequest) renderPiperState(state);
    await refreshSpeechInventory(true);
  } catch {
    speechFeedback.textContent = "Piper 设置未保存，请重试。";
  } finally {
    button.disabled = false;
  }
}

piperToggle.addEventListener("click", () => setPiperExpanded(piperActions.hidden));
enablePiper.addEventListener("click", () => changePiperInstallation(true, enablePiper));
disablePiper.addEventListener("click", () => changePiperInstallation(false, disablePiper));
window.addEventListener("focus", () => {
  if (activeFeaturePanel === speechPanel && !piperTab.hidden) refreshPiperState();
});
setInterval(() => {
  if (activeFeaturePanel === speechPanel && !piperTab.hidden) refreshPiperState();
}, 2500);

importVoiceButton.addEventListener("click", () => {
  importingVoice = true;
  speechFeedback.textContent = "";
  refreshPiperImportButton();
  notifyNative("pickSpeechModel");
});
window.receiveVoiceImport = result => {
  importingVoice = false;
  refreshPiperImportButton();
  if (result.voices) {
    speechInventory = result.voices;
    renderSpeechCatalog();
  } else {
    speechFeedback.textContent = result.error || "";
  }
};

for (const button of speechPanel.querySelectorAll("[data-speech-help]")) {
  button.addEventListener("click", () => notifyNative("openVoiceHelp", button.dataset.speechHelp));
}

const websiteSources = document.getElementById("websiteVoiceSources");
const websiteTemplate = document.getElementById("websiteVoiceSourceTemplate");

function setOnlineProviderExpanded(provider, expanded) {
  provider.querySelector(".speech-provider-toggle").setAttribute("aria-expanded", String(expanded));
  provider.querySelector(".speech-provider-body").hidden = !expanded;
}

function syncWebsiteSources(sites) {
  for (const site of sites) {
    let source = [...websiteSources.children].find(node => node.dataset.onlineProvider === site.id);
    if (!source) {
      source = websiteTemplate.content.firstElementChild.cloneNode(true);
      source.dataset.onlineProvider = site.id;
      const body = source.querySelector(".speech-provider-body");
      body.id = `voices-${site.id}`;
      source.querySelector(".speech-provider-toggle").setAttribute("aria-controls", body.id);
      websiteSources.appendChild(source);
    }
    source.querySelector(".speech-provider-toggle").textContent = site.name;
    const auth = source.querySelector("[data-website-authorization]");
    auth.hidden = !site.authorization_url;
    auth.dataset.url = site.authorization_url;
    const token = source.querySelector(".website-voice-token");
    token.hidden = !site.requires_token;
    token.querySelector("input").placeholder = site.needs_token ? "网站提供的访问令牌" : "更换访问令牌";
  }
}

async function discoverSpeech(provider, button, error, url) {
  const session = speechPanelSession;
  button.disabled = true;
  const label = button.textContent;
  button.textContent = "查询中";
  button.removeAttribute("title");
  error.hidden = true;
  try {
    const response = await fetch("/api/speech/discover", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ provider, url }),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error);
    speechInventory = result.voices;
    syncWebsiteSources(result.sites);
    if (session === speechPanelSession) {
      for (const id of result.updated) updatedVoices.add(id);
    }
    renderStatus(await api("/api/status"));
    renderSpeechCatalog();
    return true;
  } catch (failure) {
    error.textContent = failure.message || "搜索失败，请重试。";
    error.hidden = false;
    button.title = error.textContent;
    return false;
  } finally {
    button.disabled = false;
    button.textContent = label;
  }
}

speechPanel.addEventListener("click", event => {
  const source = event.target.closest("[data-online-provider]");
  if (!source) return;
  const button = event.target.closest("button");
  if (button?.matches(".speech-provider-toggle")) {
    setOnlineProviderExpanded(source, button.getAttribute("aria-expanded") !== "true");
  } else if (button?.matches("[data-search-voices]")) {
    discoverSpeech(source.dataset.onlineProvider, button, source.querySelector(".speech-provider-error"));
  } else if (button?.matches("[data-website-authorization]")) {
    if (nativeApp) notifyNative("openWebsiteAuthorization", button.dataset.url);
    else window.open(button.dataset.url, "_blank", "noopener,noreferrer");
  }
});

const websiteQuery = document.getElementById("websiteVoiceQuery");
websiteQuery.addEventListener("submit", async event => {
  event.preventDefault();
  const input = document.getElementById("websiteVoiceUrl");
  if (await discoverSpeech("web", websiteQuery.querySelector("button"), document.getElementById("websiteVoiceError"), input.value.trim())) {
    input.value = "";
  }
});

websiteSources.addEventListener("submit", async event => {
  if (!event.target.matches(".website-voice-token")) return;
  event.preventDefault();
  const form = event.target;
  const input = form.querySelector("input");
  const source = form.closest("[data-online-provider]");
  const error = source.querySelector(".speech-provider-error");
  try {
    const result = await api("/api/speech/site-token", "POST", { provider: source.dataset.onlineProvider, token: input.value.trim() });
    input.value = "";
    error.hidden = true;
    speechInventory = result.voices;
    syncWebsiteSources(result.sites);
    renderStatus(await api("/api/status"));
    renderSpeechCatalog();
  } catch {
    error.textContent = "访问令牌未保存，请检查网站提供的令牌。";
    error.hidden = false;
  }
});

async function refreshSpeechInventory(refresh = false) {
  const button = document.getElementById("refreshSystemVoices");
  button.disabled = true;
  try {
    const data = await api(`/api/speech/voices${refresh ? "?refresh=1" : ""}`);
    speechInventory = data.voices;
    syncWebsiteSources(data.sites);
    renderPiperState(data.piper);
    if (refresh) renderStatus(await api("/api/status"));
    renderSpeechCatalog();
  } catch {
    document.getElementById("speechStatus").textContent = "暂时无法读取语音包，请刷新重试。";
  } finally {
    button.disabled = false;
  }
}

async function changeVoiceAuthorization(voice, allowed, button) {
  button.disabled = true;
  try {
    renderStatus(await api("/api/speech/authorization", "POST", {
      id: voice.id, allowed, preview: allowed, consent: allowed && (voice.provider === "edge" || voice.provider.startsWith("web-")),
    }));
  } catch {
    document.getElementById("speechStatus").textContent = "语音包授权未保存，请刷新后重试。";
  } finally {
    button.disabled = false;
  }
}

function blockOutsideSpeechPanel(event) {
  if (speechPanelLocked() && !speechPanel.contains(event.target)) {
    event.preventDefault();
    event.stopImmediatePropagation();
    // Pointer presses already triggered the reminder before their click event.
    if (event.type === "pointerdown" || event.detail === 0) remindSpeechRequired();
  }
}

document.addEventListener("pointerdown", blockOutsideSpeechPanel, true);
document.addEventListener("click", blockOutsideSpeechPanel, true);

document.addEventListener("pointerdown", event => {
  if (speechPanelLocked()) return;
  if (activeFeaturePanel && !activeFeaturePanel.contains(event.target) && !featureNavigation.contains(event.target)) {
    closeFeaturePanel();
  }
});
document.addEventListener("keydown", event => {
  if (event.key !== "Escape" || !activeFeaturePanel) return;
  if (speechPanelLocked()) {
    event.preventDefault();
    remindSpeechRequired();
    return;
  }
  const button = activeFeatureButton;
  closeFeaturePanel();
  button.focus();
});

function renderConnectionCard(item) {
  const card = document.createElement("li");
  card.className = "connection-entry";

  const title = document.createElement("h3");
  title.textContent = item.product;

  const surface = document.createElement("div");
  surface.className = "connection-surface";
  if (item.label !== item.product) surface.textContent = item.label;
  surface.hidden = !surface.textContent;

  const remove = document.createElement("button");
  remove.type = "button";
  remove.className = "connection-remove";
  remove.dataset.provider = item.id;
  remove.textContent = "×";
  remove.title = "取消连接";
  remove.setAttribute("aria-label", `取消连接：${item.name}`);
  remove.disabled = integrationBusy;

  const details = document.createElement("dl");
  for (const [label, value] of [
    ["版本", item.version || "未记录"],
    ["接入方式", item.mechanism],
    ["状态", item.configured ? "已连接" : "已断联"],
  ]) {
    const term = document.createElement("dt");
    term.textContent = label;
    const definition = document.createElement("dd");
    definition.textContent = value;
    if (label === "状态") {
      definition.className = `connection-state ${item.configured ? "is-connected" : "is-disconnected"}`;
    }
    details.append(term, definition);
  }

  const autoRead = document.createElement("label");
  autoRead.className = "mac-switch connection-auto-read";
  const control = document.createElement("input");
  control.type = "checkbox";
  control.dataset.autoReadProvider = item.id;
  control.checked = item.auto_read;
  control.disabled = integrationBusy;
  control.setAttribute("aria-label", `${item.name}自动朗读`);
  const slider = document.createElement("span");
  slider.className = "slider";
  const label = document.createElement("span");
  label.className = "switch-text";
  label.textContent = "自动朗读";
  autoRead.append(control, slider, label);
  card.append(title, surface, remove, details, autoRead);
  return card;
}

function updateIntegrations(data) {
  const previous = integrationData.integrations;
  integrationData = data;
  const prompt = data.prompt || "";
  if (integrationPrompt.value !== prompt) integrationPrompt.value = prompt;
  copyIntegrationPrompt.disabled = !prompt;
  if (JSON.stringify(previous) !== JSON.stringify(data.integrations)) {
    const focused = document.activeElement?.dataset;
    integrationList.replaceChildren(...data.integrations.map(renderConnectionCard));
    if (focused?.provider || focused?.autoReadProvider) {
      const key = focused.provider ? "provider" : "autoReadProvider";
      Array.from(integrationList.querySelectorAll("button, input"))
        .find(control => control.dataset[key] === focused[key])?.focus({ preventScroll: true });
    }
  }
  integrationList.hidden = !data.integrations.length;
  integrationHelp.textContent = data.integrations.length ? "" : "暂无已登记的软件。";
}

async function refreshIntegrations() {
  if (integrationBusy || document.hidden || document.body.classList.contains("desktop-card")) return;
  if (connectionPanel.hidden && (promptPanel.hidden || integrationPrompt.value)) return;
  const requestId = ++integrationRequest;
  try {
    const data = await api("/api/integrations");
    if (!integrationBusy && requestId === integrationRequest) updateIntegrations(data);
  } catch {
    if (!integrationData.integrations.length) integrationHelp.textContent = "暂时无法加载软件连接。";
    if (!integrationPrompt.value) integrationPrompt.placeholder = "暂时无法加载提示词。";
  }
}

function setIntegrationBusy(busy) {
  integrationBusy = busy;
  if (busy) integrationRequest++;
  for (const control of integrationList.querySelectorAll(".connection-remove, .connection-auto-read input")) {
    control.disabled = busy;
  }
}

async function disconnectSoftware(provider) {
  setIntegrationBusy(true);
  integrationFeedback.textContent = "正在断开…";
  try {
    const response = await fetch("/api/integrations", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ provider, connect: false }),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error);
    updateIntegrations(data);
  } catch (error) {
    const message = error.message || "连接设置失败，请重试。";
    integrationFeedback.textContent = message;
    setIntegrationBusy(false);
    return;
  }

  try {
    const status = await api("/api/status");
    renderStatus(status);
    integrationFeedback.textContent = "已取消连接并移除登记。";
  } catch (error) {
    integrationFeedback.textContent = "连接状态已更新。朗读设置将在下次刷新时同步。";
  } finally {
    setIntegrationBusy(false);
  }
}

integrationList.addEventListener("click", event => {
  const button = event.target.closest(".connection-remove");
  if (button && !integrationBusy) disconnectSoftware(button.dataset.provider);
});
integrationList.addEventListener("change", async event => {
  const control = event.target;
  const provider = control.dataset.autoReadProvider;
  if (!provider || integrationBusy) return;
  setIntegrationBusy(true);
  let data;
  try {
    data = await api("/api/integrations/auto-read", "POST", { provider, enabled: control.checked });
    integrationFeedback.textContent = "";
  } catch {
    control.checked = !control.checked;
    integrationFeedback.textContent = "自动朗读设置未保存，请重试。";
  } finally {
    setIntegrationBusy(false);
  }
  if (data) updateIntegrations(data);
});
copyIntegrationPrompt.addEventListener("click", async () => {
  try {
    if (nativeApp) {
      notifyNative("copyText", integrationPrompt.value);
    } else {
      await navigator.clipboard.writeText(integrationPrompt.value);
    }
    copyIntegrationPrompt.textContent = "已复制";
  } catch {
    integrationPrompt.select();
    copyIntegrationPrompt.textContent = "按 ⌘C 复制";
  }
  clearTimeout(copyFeedbackTimer);
  copyFeedbackTimer = setTimeout(() => {
    copyIntegrationPrompt.textContent = "复制提示词";
  }, 2000);
});
window.addEventListener("focus", refreshIntegrations);
setInterval(refreshIntegrations, 3_000);

function updateRateLabel() {
  const v = parseInt(document.getElementById("rateRange").value, 10);
  document.getElementById("rateLabel").textContent = (v >= 0 ? "+" : "") + v + "%";
}

const clearReadingView = document.getElementById("clearReadingView");
const readingViewActions = {
  chunks: { label: "清空朗读", path: "/api/document/clear", hasItems: data => Boolean(data.text) },
  queue: { label: "清空排队", path: "/api/queue/clear", hasItems: data => data.queue.length + data.manual_queue.length > 0 },
  history: { label: "清空历史", path: "/api/history/clear", hasItems: data => data.history.length > 0 },
};
let activeReadingTab = "chunks";
let clearingReadingView = false;

function syncReadingViewControls() {
  document.getElementById("charCount").hidden = activeReadingTab !== "chunks" || !latestStatus?.text;
  const action = readingViewActions[activeReadingTab];
  clearReadingView.textContent = action.label;
  clearReadingView.disabled = clearingReadingView || !latestStatus || !action.hasItems(latestStatus);
}

clearReadingView.addEventListener("click", async () => {
  if (clearReadingView.disabled || !latestStatus) return;
  const tab = activeReadingTab;
  const action = readingViewActions[tab];
  const payload = tab === "chunks" ? { document_id: latestStatus.document_id } : {};
  clearingReadingView = true;
  clearReadingView.removeAttribute("title");
  syncReadingViewControls();
  try {
    renderStatus(await api(action.path, "POST", payload));
  } catch {
    clearReadingView.title = "清空失败，请重试。";
  } finally {
    clearingReadingView = false;
    syncReadingViewControls();
  }
});

function switchTab(tab) {
  activeReadingTab = tab;
  document.querySelectorAll(".seg-btn").forEach(button => {
    const active = button.dataset.tab === tab;
    button.classList.toggle("active", active);
    button.setAttribute("aria-pressed", String(active));
  });
  document.querySelectorAll(".tab-panel").forEach(p => p.classList.toggle("active", p.id === `tab-${tab}`));
  syncReadingViewControls();
}

function renderChunks(chunks, currentIdx, state, missingChunks) {
  const container = document.getElementById("chunkList");
  if (!chunks || chunks.length === 0) {
    lastDocSignature = "";
    lastActiveChunk = -1;
    container.innerHTML = '<div class="empty-state">暂无朗读内容</div>';
    return;
  }

  const sig = JSON.stringify(chunks);
  if (sig !== lastDocSignature) {
    lastDocSignature = sig;
    container.innerHTML = "";
    chunks.forEach((txt, idx) => {
      const div = document.createElement("div");
      div.className = "chunk-item";
      div.dataset.idx = String(idx);
      div.onclick = () => jumpToChunk(idx);

      const num = document.createElement("span");
      num.className = "chunk-num";
      num.textContent = String(idx + 1).padStart(2, "0");

      const body = document.createElement("span");
      body.textContent = txt;

      div.appendChild(num);
      div.appendChild(body);
      container.appendChild(div);
    });
  }

  const missing = new Set(missingChunks);
  const items = container.querySelectorAll(".chunk-item");
  items.forEach((el, idx) => {
    el.classList.toggle("has-missing-audio", missing.has(idx));
    el.classList.remove("active", "interrupted");
    if (idx === currentIdx) {
      if (state === "interrupted") el.classList.add("interrupted");
      else if (state === "playing" || state === "generating" || state === "paused" || currentIdx > 0) {
        el.classList.add("active");
      }
    }
  });

  if (currentIdx !== lastActiveChunk && items[currentIdx]) {
    lastActiveChunk = currentIdx;
    const panel = container.closest(".tab-panel");
    const row = items[currentIdx].getBoundingClientRect();
    const visible = panel.getBoundingClientRect();
    const delta = row.top < visible.top ? row.top - visible.top : Math.max(0, row.bottom - visible.bottom);
    if (panel.classList.contains("active") && delta) panel.scrollBy({ top: delta, behavior: "smooth" });
  }
}

function historySource(item) {
  const source = String(item.source || "文本");
  return source === "手动粘贴" || source.startsWith("粘贴导入") ? "剪贴板" : source;
}

function renderReadingQueue(queue, manualQueue) {
  const count = document.getElementById("queueCount");
  const label = [queue.length && `自动 ${queue.length} 条`, manualQueue.length && `手动 ${manualQueue.length} 条`].filter(Boolean).join(" · ");
  if (count.textContent !== label) count.textContent = label;

  const signature = JSON.stringify([queue, manualQueue]);
  if (signature === lastQueueSignature) return;
  lastQueueSignature = signature;

  const list = document.getElementById("readingQueue");
  if (!queue.length && !manualQueue.length) {
    const empty = document.createElement("li");
    empty.className = "empty-state";
    empty.textContent = "暂无待朗读内容";
    list.replaceChildren(empty);
    return;
  }

  const items = [...queue, ...manualQueue];
  list.replaceChildren(...items.map((item, index) => {
    const row = document.createElement("li");
    row.className = "history-item reading-queue-item";
    row.classList.toggle("has-missing-audio", Boolean(item.has_missing_audio));
    const content = document.createElement("div");
    content.className = "queue-entry-copy";
    const line = document.createElement("span");
    line.className = "history-line";
    const source = document.createElement("span");
    source.className = "history-source";
    source.textContent = `${historySource(item)}：`;
    const preview = document.createElement("span");
    preview.className = "history-preview";
    preview.textContent = item.preview;
    line.append(source, preview);
    const mode = document.createElement("span");
    mode.className = "history-meta";
    mode.textContent = index < queue.length ? "自动朗读" : "手动待朗读";
    content.append(line, mode);
    const cancel = document.createElement("button");
    cancel.type = "button";
    cancel.className = "history-remove";
    cancel.textContent = "×";
    cancel.title = "取消并移入历史朗读";
    cancel.setAttribute("aria-label", `取消第 ${index + 1} 条排队，来源 ${historySource(item)}`);
    cancel.onclick = () => cancelQueueItem(item.id, cancel, index);
    row.append(content, cancel);
    return row;
  }));
}

async function cancelQueueItem(id, button, index) {
  const feedback = document.getElementById("queueFeedback");
  feedback.textContent = "";
  button.disabled = true;
  try {
    const status = await api("/api/queue/cancel", "POST", { id });
    const restoreFocus = document.activeElement === button || document.activeElement === document.body;
    renderStatus(status);
    if (restoreFocus) {
      const remaining = document.querySelectorAll("#readingQueue .history-remove");
      (remaining[Math.min(index, remaining.length - 1)] || document.querySelector('[data-tab="queue"]')).focus();
    }
  } catch {
    button.disabled = false;
    feedback.textContent = "未能取消这条排队内容，请重试。";
  }
}

let expandedHistoryId = null;

function toggleHistoryRestore(id) {
  expandedHistoryId = expandedHistoryId === id ? null : id;
  for (const card of document.querySelectorAll("#historyList .history-item")) {
    const expanded = card.dataset.historyId === expandedHistoryId;
    card.classList.toggle("is-restore-open", expanded);
    card.querySelector(".history-open").setAttribute("aria-expanded", String(expanded));
    card.querySelector(".history-restore").hidden = !expanded;
  }
}

function renderHistory(history) {
  const signature = JSON.stringify(history.map(item => [item.id, item.updated_at, item.outcome, item.has_missing_audio, item.can_restore]));
  if (signature === lastHistorySignature) return;
  lastHistorySignature = signature;
  if (!history.some(item => item.id === expandedHistoryId)) expandedHistoryId = null;
  const box = document.getElementById("historyList");
  if (!history.length) {
    box.innerHTML = '<div class="empty-state">暂无历史记录</div>';
    return;
  }

  const cards = history.map((item, index) => {
    const card = document.createElement("div");
    card.className = "history-item";
    card.dataset.historyId = item.id;
    card.classList.toggle("has-missing-audio", item.has_missing_audio);
    const expanded = item.id === expandedHistoryId;
    card.classList.toggle("is-restore-open", expanded);

    const open = document.createElement("button");
    open.type = "button";
    open.className = "history-open";
    open.setAttribute("aria-expanded", String(expanded));
    open.onclick = () => toggleHistoryRestore(item.id);

    const line = document.createElement("span");
    line.className = "history-line";
    const source = document.createElement("span");
    source.className = "history-source";
    source.textContent = `${historySource(item)}：`;
    const preview = document.createElement("span");
    preview.className = "history-preview";
    preview.textContent = item.preview || item.text || "";
    line.append(source, preview);

    const meta = document.createElement("span");
    meta.className = "history-meta";
    meta.textContent = [item.outcome === "cancelled" ? "已取消" : "", `${item.chars || 0} 字`, item.updated_at].filter(Boolean).join(" · ");
    open.append(line, meta);

    const restore = document.createElement("button");
    restore.type = "button";
    restore.className = "history-restore mac-btn subtle-btn sm";
    restore.textContent = "恢复朗读";
    restore.hidden = !expanded;
    restore.disabled = !item.can_restore;
    restore.onclick = () => selectHistory(item.id, restore);
    card.append(open, restore);
    if (typeof item.id === "string" && item.id) {
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "history-remove";
      remove.textContent = "×";
      remove.title = "移除这条历史";
      remove.setAttribute("aria-label", `移除第 ${index + 1} 条历史，来源 ${historySource(item)}`);
      remove.onclick = () => removeHistory(item.id, remove, index);
      card.append(remove);
    }
    return card;
  });
  box.replaceChildren(...cards);
}

async function removeHistory(id, button, index) {
  const feedback = document.getElementById("historyFeedback");
  feedback.textContent = "";
  button.disabled = true;
  try {
    const status = await api("/api/remove_history", "POST", { id });
    const restoreFocus = document.activeElement === button || document.activeElement === document.body;
    renderStatus(status);
    if (restoreFocus) {
      const remaining = document.querySelectorAll("#historyList .history-remove");
      const target = remaining[Math.min(index, remaining.length - 1)] ||
        document.querySelector('[data-tab="history"]');
      target.focus();
    }
  } catch {
    button.disabled = false;
    feedback.textContent = "未能移除这条历史，请重试。";
  }
}

function resetTickerAnimation() {
  tickerAnimation?.cancel();
  tickerAnimation = null;
  tickerPlaybackId = null;
  tickerText.classList.remove("is-moving");
}

function renderCompactPlayback(data) {
  const hasText = !!data.text;
  const playing = hasText && data.state === "playing";
  const paused = hasText && data.state === "paused";
  updateWaveform(compactWaveform, data);

  const chunks = data.chunks || [];
  const activeChunk = chunks[data.current_idx] || "";
  const playback = data.playback;
  if ((!playing && !paused) || !playback?.duration || !activeChunk ||
      reduceMotion.matches) {
    resetTickerAnimation();
    const preview = (playing || paused) && activeChunk ? activeChunk : chunks[0] || data.text || "";
    tickerText.textContent = !hasText ? "" : data.reading_error
      ? data.last_error
      : preview.replace(/\s+/g, " ").slice(0, 100);
    return;
  }

  const elapsed = playback.elapsed * 1000;
  if (playback.id !== tickerPlaybackId) {
    resetTickerAnimation();
    tickerPlaybackId = playback.id;
    tickerText.textContent = activeChunk;
    tickerText.classList.add("is-moving");
    tickerAnimation = tickerText.animate([
      { transform: `translateX(${tickerViewport.clientWidth}px)` },
      { transform: `translateX(-${tickerText.offsetWidth}px)` },
    ], { duration: playback.duration * 1000, fill: "both" });
    tickerAnimation.currentTime = elapsed;
  }
  if (paused) {
    tickerAnimation.pause();
    tickerAnimation.currentTime = elapsed;
  } else if (tickerAnimation.playState === "paused") {
    tickerAnimation.currentTime = elapsed;
    tickerAnimation.play();
  } else if (Math.abs(tickerAnimation.currentTime - elapsed) > 350) {
    tickerAnimation.currentTime = elapsed;
  }
}

function renderClipboardFeedback(importedAt) {
  if (!importedAt || importedAt <= lastClipboardImportAt) return;
  lastClipboardImportAt = importedAt;
  clearTimeout(importFeedbackTimer);

  const remaining = importedAt + IMPORT_FEEDBACK_MS - Date.now();
  importButton.classList.toggle("is-imported", remaining > 0);
  if (remaining > 0) {
    importButton.title = "已导入";
    importFeedbackTimer = setTimeout(() => {
      importButton.classList.remove("is-imported");
      if (importButton.title === "已导入") importButton.removeAttribute("title");
    }, remaining);
  }
}

function renderStatus(data) {
  const previousVoiceState = JSON.stringify([latestStatus?.config.authorized_voices, latestStatus?.selected_voice]);
  latestStatus = data;
  renderVoiceOptions(data);
  const locked = speechPanelLocked();
  speechRequirement.hidden = !locked;
  if (locked && activeFeaturePanel !== speechPanel && !document.body.classList.contains("desktop-card")) {
    openFeaturePanel(speechButton);
  }
  if (previousVoiceState !== JSON.stringify([data.config.authorized_voices, data.selected_voice])) {
    renderSpeechCatalog();
  }
  renderClipboardFeedback(data.clipboard_imported_at_ms);
  currentState = data.state;
  const compact = document.body.classList.contains("desktop-card");
  if (compact) renderCompactPlayback(data);
  const total = data.chunk_total || 0;
  const idx = data.chunk_index || 0;
  const prog = total > 0 ? `第 ${idx} / ${total} 段` : "";

  const manuallyPaused = currentState === "interrupted" && !data.reading_error;
  const displayState = manuallyPaused ? "paused" : currentState;
  const statusMap = {
    idle: data.completed ? "已读完" : data.current_idx > 0 ? `待续读 · 停在${prog}` : "待机",
    generating: `正在合成语音 · ${prog}`,
    playing: `正在朗读 · ${prog}`,
    paused: `已暂停 · ${prog}`,
    interrupted: `已中断 · 停在${prog}`,
  };
  mainWaveform.setAttribute("aria-label", statusMap[displayState] || displayState);
  updateWaveform(mainWaveform, data);
  syncWaterMotion(data);
  document.getElementById("characterCount").textContent = `${(data.text || "").length} 字`;
  document.getElementById("segmentCount").textContent = `${total} 段`;
  const sourceBadge = document.getElementById("sourceBadge");
  sourceBadge.hidden = !data.text;
  sourceBadge.textContent = `来源：${data.source}`;
  sourceBadge.title = sourceBadge.textContent;

  const btnPlay = document.getElementById("btnPlay");
  const active = currentState === "playing" || currentState === "generating";
  const canResume = currentState === "paused" || currentState === "interrupted" ||
    (currentState === "idle" && !data.completed && data.current_idx > 0 && data.current_idx < total);
  const playLabel = active ? "停止" : canResume ? "继续" : "朗读";
  document.getElementById("btnPlayLabel").textContent = playLabel;
  btnPlay.querySelector("kbd").textContent = active ? "⌥S" : "⌥A";
  btnPlay.setAttribute("aria-label", playLabel);
  btnPlay.title = playLabel;
  btnPlay.classList.toggle("is-active", active);
  btnPlay.classList.toggle("is-resumable", canResume);
  btnPlay.disabled = compact && !data.text && !data.queue?.length && !data.manual_queue?.length;
  clearCurrentButton.hidden = !compact || !data.text;
  document.getElementById("btnReplay").disabled = compact && !data.text;

  const errBox = document.getElementById("errorBox");
  if (data.last_error && !manuallyPaused) {
    errBox.textContent = data.last_error;
    errBox.style.display = "block";
  } else {
    errBox.style.display = "none";
  }

  if (data.config && !pendingSettings.has("queue_reading")) {
    document.getElementById("queueReading").checked = !!data.config.queue_reading;
  }
  renderChunks(data.chunks || [], data.current_idx || 0, displayState, data.missing_chunks || []);
  renderHistory(data.history || []);
  renderReadingQueue(data.queue || [], data.manual_queue || []);
  syncReadingViewControls();


}

async function init() {
  const data = await api("/api/status");
  const r = parseInt(data.config.rate || "+30%", 10);
  document.getElementById("rateRange").value = r;
  updateRateLabel();

  renderStatus(data);
  setInterval(async () => {
    try { renderStatus(await api("/api/status")); } catch (e) {}
    if (activeFeaturePanel === audioStoragePanel) refreshAudioStorage();
  }, 900);
}

async function saveSettings(key) {
  const percent = Number(document.getElementById("rateRange").value);
  const values = {
    queue_reading: document.getElementById("queueReading").checked,
    rate: `${percent >= 0 ? "+" : ""}${percent}%`,
  };
  const control = {
    queue_reading: document.getElementById("queueReading"),
  }[key];
  if (control) {
    control.disabled = true;
    pendingSettings.add(key);
  }
  try {
    await api("/api/config", "POST", { [key]: values[key] });
  } finally {
    if (control) {
      pendingSettings.delete(key);
      control.disabled = false;
    }
  }
}

clearCurrentButton.addEventListener("click", async () => {
  const documentId = latestStatus?.document_id;
  if (!documentId) return;
  const restoreFocus = document.activeElement === clearCurrentButton;
  clearCurrentButton.disabled = true;
  try {
    const status = await api("/api/document/clear", "POST", { document_id: documentId });
    clearCurrentButton.title = clearCurrentButton.getAttribute("aria-label");
    renderStatus(status);
    if (!status.text && restoreFocus) document.getElementById("btnPlay").focus();
  } catch {
    clearCurrentButton.title = "未能移入历史，请重试";
  } finally {
    clearCurrentButton.disabled = false;
  }
});

function playButtonAction() {
  if (["playing", "generating"].includes(currentState)) {
    return togglePause();
  }
  return playOrResume();
}

async function playOrResume() {
  renderStatus(await api("/api/hotkey/play", "POST", {}));
}

async function togglePause() {
  renderStatus(await api("/api/hotkey/toggle_pause", "POST", {}));
}

async function replayAll() {
  renderStatus(await api("/api/hotkey/replay", "POST", {}));
}

async function importClipboard() {
  importButton.disabled = true;
  try {
    const data = await api("/api/import_clipboard", "POST", { auto_play: true });
    if (data.imported) {
          switchTab("chunks");
    } else {
      importButton.title = data.last_error || "导入失败";
    }
    renderStatus(data);
  } finally {
    importButton.disabled = false;
  }
}

async function jumpToChunk(idx) {
  renderStatus(await api("/api/jump", "POST", { index: idx }));
}

async function selectHistory(id, button) {
  const feedback = document.getElementById("historyFeedback");
  feedback.textContent = "";
  button.disabled = true;
  try {
    const data = await api("/api/select_history", "POST", { id });
    if (expandedHistoryId === id) toggleHistoryRestore(id);
    if (!data.restored_queued) switchTab("chunks");
    renderStatus(data);
  } catch {
    feedback.textContent = "这条历史朗读暂时无法恢复。";
  } finally {
    button.disabled = false;
  }
}

async function testVoice() {
  const v = parseInt(document.getElementById("rateRange").value, 10);
  const rate = (v >= 0 ? "+" : "") + v + "%";
  renderStatus(await api("/api/speak", "POST", {
    text: "你好，欢迎使用 VoiceReader。现在已支持防断链重试、断点精准续读，以及跨软件一键导入粘贴朗读。",
    source: "音色试听",
    rate,
    record_history: false,
  }));
}

init().catch(() => {
  const error = document.getElementById("errorBox");
  error.textContent = "无法连接朗读服务，请重新打开 VoiceReader。";
  error.style.display = "block";
});
