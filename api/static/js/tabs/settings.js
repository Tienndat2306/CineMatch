import { fetchLibrary, showToast, state, t } from "../state.js";

export async function loadOpsStats() {
  document.getElementById("sessionIdText").textContent = state.sessionId;
  const res = await fetch("/ops/freshness");
  const data = await res.json();
  const m = data.movies || {};
  document.getElementById("opsStats").innerHTML = `
    <div class="stat-row"><span>${t("ops_total")}</span><strong>${m.total_movies ?? 0}</strong></div>
    <div class="stat-row"><span>${t("ops_embedded")}</span><strong>${data.embedded_movies ?? 0}</strong></div>
    <div class="stat-row"><span>${t("ops_now")}</span><strong>${m.now_playing ?? 0}</strong></div>
    <div class="stat-row"><span>${t("ops_up")}</span><strong>${m.upcoming ?? 0}</strong></div>
  `;
}

export function initSettings({ onLanguageChange }) {
  document.getElementById("openDataOpsBtn").onclick = () => { location.hash = "#data-ops"; };
  document.getElementById("setLangVi").onclick = () => { state.lang = "vi"; onLanguageChange(); };
  document.getElementById("setLangEn").onclick = () => { state.lang = "en"; onLanguageChange(); };

  document.getElementById("copySyncBtn").onclick = async () => {
    try {
      await navigator.clipboard.writeText(state.sessionId);
      showToast(t("toast_copied"));
    } catch {
      showToast(state.sessionId);
    }
  };

  document.getElementById("restoreSyncBtn").onclick = async () => {
    const raw = document.getElementById("syncCodeInput").value.trim();
    const uuidRe = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
    if (!uuidRe.test(raw)) {
      showToast(t("toast_invalid_uuid"));
      return;
    }
    state.sessionId = raw.toLowerCase();
    localStorage.setItem("cinematch_session_id", state.sessionId);
    document.getElementById("syncCodeInput").value = "";
    await fetchLibrary();
    loadOpsStats();
    showToast(t("toast_restored"));
  };

  document.getElementById("resetSessionBtn").onclick = async () => {
    state.sessionId = crypto.randomUUID();
    localStorage.setItem("cinematch_session_id", state.sessionId);
    await fetchLibrary();
    loadOpsStats();
    showToast("Session reset!");
  };
}
