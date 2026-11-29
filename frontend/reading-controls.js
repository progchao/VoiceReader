// The playback controls share one status and one set of commands across all views.
const mainPlay = document.getElementById("btnPlay");
const mainReplay = document.getElementById("btnReplay");
const readingRetryButton = document.getElementById("readingRetryTemplate").content.firstElementChild.cloneNode(true);
let readingRetryAttempt;
let readingRequestRevision = 0;
let pendingReadingRequests = 0;
let readingRetryFade;
let petRetryAttention = false;

function renderPlayButton(button, label, active, disabled) {
  button.title = label;
  button.setAttribute("aria-label", label);
  button.classList.toggle("is-active", active);
  button.disabled = disabled;
}

function renderPlaybackControls(status, { compact, pet }) {
  const active = status.state === "playing" || status.state === "generating";
  const paused = status.state === "paused" || status.state === "interrupted" ||
    (status.state === "idle" && !status.completed && status.current_idx > 0 &&
      status.current_idx < status.chunk_total);
  const blocked = Boolean(status.reading_error || (readingRetryAttempt && !readingRetryAttempt.fading));
  const empty = !status.text && !status.queue?.length && !status.manual_queue?.length;
  const label = active ? (compact ? "暂停" : "停止") : paused && !blocked ? "继续" : "朗读";
  renderPlayButton(mainPlay, label, active, blocked || (compact && empty));
  document.getElementById("btnPlayLabel").textContent = label;
  mainPlay.querySelector("kbd").textContent = active ? "⌥S" : "⌥A";
  mainPlay.classList.toggle("is-resumable", paused && !blocked);
  mainReplay.disabled = blocked || (compact && !status.text);
  if (!pet) return;
  renderPlayButton(petPlay, active ? "暂停" : label, active, blocked || empty);
  petReplay.disabled = blocked || !status.text;
}

function playButtonAction() {
  if (latestStatus?.reading_error) return;
  if (["playing", "generating"].includes(latestStatus?.state)) return togglePause();
  return playOrResume();
}

async function requestReadingChange(path, payload = {}) {
  readingRequestRevision++;
  pendingReadingRequests++;
  try {
    return await api(path, "POST", payload);
  } finally {
    pendingReadingRequests--;
  }
}

async function playOrResume() {
  renderStatus(await requestReadingChange("/api/hotkey/play"));
}

async function togglePause() {
  renderStatus(await requestReadingChange("/api/hotkey/toggle_pause"));
}

async function replayAll() {
  if (latestStatus?.reading_error) return;
  renderStatus(await requestReadingChange("/api/hotkey/replay"));
}

function clearReadingRetryAttempt() {
  readingRetryAttempt = null;
  readingRetryFade?.cancel();
  readingRetryFade = undefined;
  readingRetryButton.classList.remove("is-resolved");
}

function showReadingRetrySuccess(attempt) {
  attempt.fading = true;
  if (reduceMotion.matches) {
    clearReadingRetryAttempt();
    return;
  }
  const fade = readingRetryButton.animate([{ opacity: 1 }, { opacity: 0 }], {
    duration: 500, easing: "ease-out", fill: "forwards",
  });
  readingRetryFade = fade;
  readingRetryButton.classList.add("is-resolved");
  fade.finished.then(() => {
    if (readingRetryAttempt !== attempt) return;
    clearReadingRetryAttempt();
    if (latestStatus) renderReadingRetry(latestStatus);
  }, () => {});
}

function renderReadingRetry(status) {
  const attempt = readingRetryAttempt;
  if (attempt) {
    if (attempt.documentId !== status.document_id ||
        (attempt.job !== null && (status.reading_error || status.reading_job_id !== attempt.job))) {
      clearReadingRetryAttempt();
    } else if (attempt.job !== null && !attempt.fading) {
      if (status.last_audible_job === attempt.job) showReadingRetrySuccess(attempt);
      else if (status.state !== "generating") clearReadingRetryAttempt();
    }
  }

  const retry = readingRetryAttempt;
  const hasTarget = status.document_id && Number.isInteger(status.current_idx) &&
    status.current_idx >= 0 && status.current_idx < (status.chunks?.length || 0);
  const pet = !desktopPet.hidden;
  const compact = document.body.classList.contains("desktop-card");
  const visible = hasTarget && (status.reading_error || retry);
  const chunk = retry?.chunk ?? status.current_idx;
  const host = !visible ? null : pet ? petScene : compact ? compactText.parentElement :
    document.getElementById("chunkList").children[chunk];
  const previousHost = readingRetryButton.parentElement;
  if (previousHost !== host) {
    previousHost?.classList.remove("has-reading-retry");
    if (host) host.append(readingRetryButton);
    else readingRetryButton.remove();
    host?.classList.add("has-reading-retry");
  }
  readingRetryButton.disabled = Boolean(retry);
  const needsAttention = pet && Boolean(host);
  if (petRetryAttention !== needsAttention) {
    petRetryAttention = needsAttention;
    if (pet) notifyNative("desktopPetRetryState", needsAttention);
  }
}

readingRetryButton.addEventListener("click", async event => {
  event.stopPropagation();
  const status = latestStatus;
  if (!status?.reading_error || readingRetryAttempt) return;
  const attempt = { documentId: status.document_id, chunk: status.current_idx, job: null, fading: false };
  readingRetryAttempt = attempt;
  readingRetryButton.title = "重试当前段";
  renderReadingRetry(status);
  try {
    const next = await requestReadingChange("/api/reading/retry", {
      document_id: attempt.documentId, chunk_index: attempt.chunk, job_id: status.reading_job_id,
    });
    if (readingRetryAttempt !== attempt) return;
    if (Number.isInteger(next.retry_job_id)) attempt.job = next.retry_job_id;
    else clearReadingRetryAttempt();
    renderStatus(next);
    scheduleStatusRefresh();
  } catch {
    clearReadingRetryAttempt();
    readingRetryButton.title = "重试请求未完成";
    if (latestStatus) renderStatus(latestStatus);
  }
});
