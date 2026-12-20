import { I18N } from "../i18n.js";
import { navigateToMovie, showToast, state, t } from "../state.js";

// =========================================================================
// DATA OPS: Airflow Sync, TMDB Ingestion, Activity & Task Log Viewer
// =========================================================================
let adminPin = sessionStorage.getItem("cinematch_admin_pin") || "";
let opsPollTimer = null;
let opsActiveLogTab = "pipeline";
let opsPrevRunStates = {};
let opsLastStatusData = null;
let opsActiveLogContext = null;
const tmdbSelectedMap = new Map(); // key: `${media_type}:${tmdb_id}` -> item
let tmdbSearchAbortCtrl = null;
let tmdbLastQuery = "";
let lastTmdbResults = null;
const pendingIngestKeys = new Set(); // key: `${media_type}:${tmdb_id}`

function escHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function adminHeaders(extra = {}) {
  const h = { ...extra };
  if (adminPin) h["X-Admin-Pin"] = adminPin;
  return h;
}

function formatLocalDateTime(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso);
  return d.toLocaleString(state.lang === "en" ? "en-GB" : "vi-VN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  });
}

function formatRelativeTime(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const diffSec = Math.floor((Date.now() - d.getTime()) / 1000);
  if (diffSec < 0) {
    const fwdMin = Math.ceil(Math.abs(diffSec) / 60);
    if (fwdMin < 60) return state.lang === "en" ? `in ${fwdMin}m` : `sau ${fwdMin} phút`;
    const fwdHr = Math.round(fwdMin / 60);
    if (fwdHr < 48) return state.lang === "en" ? `in ${fwdHr}h` : `sau ${fwdHr} giờ`;
    return state.lang === "en" ? `in ${Math.round(fwdHr / 24)}d` : `sau ${Math.round(fwdHr / 24)} ngày`;
  }
  if (diffSec < 45) return state.lang === "en" ? "just now" : "vừa xong";
  const mins = Math.floor(diffSec / 60);
  if (mins < 60) return state.lang === "en" ? `${mins} min ago` : `${mins} phút trước`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 48) return state.lang === "en" ? `${hrs}h ago` : `${hrs} giờ trước`;
  const days = Math.floor(hrs / 24);
  return state.lang === "en" ? `${days} days ago` : `${days} ngày trước`;
}

function formatDurationSec(sec) {
  if (sec === null || sec === undefined || Number.isNaN(Number(sec))) return "—";
  const s = Math.max(0, Math.round(Number(sec)));
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  const r = s % 60;
  return `${m}m ${r}s`;
}

const FRIENDLY_TASKS = {
  fetch_lists: { vi: "Quét danh sách phim rạp", en: "Scan theater listings" },
  fetch_and_load: { vi: "Cập nhật phim chiếu rạp", en: "Update theatrical movies" },
  fetch_genres: { vi: "Cập nhật danh mục thể loại", en: "Update movie genres" },
  refresh_imdb_ratings: { vi: "Cập nhật điểm đánh giá IMDb", en: "Update IMDb ratings" },
  load_imdb_ratings: { vi: "Cập nhật điểm đánh giá IMDb", en: "Update IMDb ratings" },
  refresh_tv_series: { vi: "Cập nhật phim bộ mới", en: "Update TV series" },
  backfill_movies: { vi: "Mở rộng kho phim lẻ", en: "Expand movie catalog" },
  backfill_tv: { vi: "Mở rộng kho phim bộ", en: "Expand TV series catalog" },
  ingest_titles: { vi: "Thêm phim theo yêu cầu", en: "Add selected titles" },
  ingest_bronze: { vi: "Tải dữ liệu phim mới", en: "Download new titles" },
  dbt_build: { vi: "Chuẩn hóa dữ liệu kho phim", en: "Process catalog data" },
  dbt_build_refs: { vi: "Chuẩn hóa dữ liệu kho phim", en: "Process catalog data" },
  embed_movies: { vi: "Cập nhật hệ thống gợi ý AI", en: "Update AI recommendations" },
  embed_new_titles: { vi: "Cập nhật hệ thống gợi ý AI", en: "Update AI recommendations" },
  source_freshness: { vi: "Kiểm tra độ mới dữ liệu", en: "Verify data freshness" },
  refresh_original_posters: { vi: "Làm mới ảnh poster gốc", en: "Refresh original posters" },
  build_item_neighbors: { vi: "Tối ưu độ tương đồng phim", en: "Optimize movie similarity" },
  load_movielens: { vi: "Nạp dữ liệu đánh giá cộng đồng", en: "Load community ratings" },
};

const FRIENDLY_DAGS = {
  tmdb_daily: { vi: "Cập nhật phim chiếu rạp hằng ngày", en: "Daily Theatrical Movies Sync" },
  weekly_refs: { vi: "Cập nhật điểm IMDb & Phim bộ hằng tuần", en: "Weekly Ratings & TV Series Sync" },
  catalog_ingest: { vi: "Nạp thêm phim mới", en: "Catalog Expansion" },
};

function friendlyTaskName(taskId) {
  const m = FRIENDLY_TASKS[taskId];
  return m ? (m[state.lang] || m.vi) : taskId;
}

function friendlyDagName(dagId) {
  const m = FRIENDLY_DAGS[dagId];
  return m ? (m[state.lang] || m.vi) : dagId;
}

function friendlySchedule(sched) {
  if (!sched) return t("ops_manual_only");
  const s = String(sched).trim();
  if (s === "0 2 * * *") return state.lang === "en" ? "Every day at 02:00" : "Hằng ngày lúc 02:00";
  if (s === "0 3 * * 0") return state.lang === "en" ? "Every Sunday at 03:00" : "Chủ Nhật hằng tuần lúc 03:00";
  if (s.toLowerCase().includes("never") || s.toLowerCase().includes("external")) return t("ops_manual_only");
  return s;
}

function friendlyRunType(rt) {
  const s = String(rt || "").toLowerCase();
  if (s === "scheduled") return state.lang === "en" ? "Scheduled" : "Tự động theo lịch";
  if (s === "manual") return state.lang === "en" ? "Manual" : "Chạy thủ công";
  return s || (state.lang === "en" ? "Manual" : "Thủ công");
}

function friendlyStateLabel(runState) {
  const s = String(runState || "").toLowerCase();
  const map = {
    success: { vi: "Hoàn tất", en: "Completed" },
    running: { vi: "Đang chạy", en: "Running" },
    queued: { vi: "Đang chờ", en: "Queued" },
    scheduled: { vi: "Đang chờ", en: "Queued" },
    failed: { vi: "Có lỗi", en: "Failed" },
    upstream_failed: { vi: "Bị dừng", en: "Stopped" },
    paused: { vi: "Tạm dừng", en: "Paused" },
  };
  const entry = map[s];
  return entry ? (entry[state.lang] || entry.vi) : (state.lang === "en" ? "Waiting" : "Chờ xử lý");
}

function friendlyPipelineNote(task, msg) {
  const m = String(msg || "").trim();
  if (!m) return "—";
  if (/^http_errors=0$/i.test(m)) return state.lang === "en" ? "Completed with no errors" : "Hoàn tất, không có lỗi";
  const errMatch = m.match(/^http_errors=(\d+)$/i);
  if (errMatch) {
    const n = Number(errMatch[1]);
    return state.lang === "en" ? `${n} title(s) skipped due to network error` : `Bỏ qua ${n} phim do lỗi kết nối`;
  }
  if (m.startsWith("model=")) {
    const sk = m.match(/skipped=(\d+)/i);
    if (sk) {
      return state.lang === "en"
        ? `${Number(sk[1]).toLocaleString()} unchanged titles skipped`
        : `Giữ nguyên ${Number(sk[1]).toLocaleString()} phim không thay đổi`;
    }
    return state.lang === "en" ? "AI recommendation index updated" : "Đã cập nhật chỉ mục gợi ý AI";
  }
  if (m.includes("movies=") && m.includes("tv=")) {
    const mm = m.match(/movies=(\d+)/i);
    const mt = m.match(/tv=(\d+)/i);
    const titlesPart = m.includes("|") ? m.split("|").slice(1).join("|").trim() : "";
    const parts = [];
    if (mm && Number(mm[1]) > 0) parts.push(state.lang === "en" ? `${mm[1]} movie(s)` : `${mm[1]} phim lẻ`);
    if (mt && Number(mt[1]) > 0) parts.push(state.lang === "en" ? `${mt[1]} TV series` : `${mt[1]} phim bộ`);
    const summary = parts.join(", ");
    if (summary && titlesPart) return `${summary} · ${titlesPart}`;
    return titlesPart || summary || "—";
  }
  return m;
}

function friendlyRowsResult(r) {
  const out = r.rows_out;
  if (out === null || out === undefined) return "—";
  const n = Number(out);
  const isCatalogAdd = ["fetch_and_load", "backfill_movies", "backfill_tv", "ingest_titles"].includes(r.task);
  if (isCatalogAdd) {
    return state.lang === "en" ? `+${n.toLocaleString()} titles` : `+${n.toLocaleString()} phim`;
  }
  if (r.task === "embed_movies") {
    return n === 0
      ? (state.lang === "en" ? "Up to date" : "Đã đầy đủ")
      : (state.lang === "en" ? `${n.toLocaleString()} updated` : `Cập nhật ${n.toLocaleString()} phim`);
  }
  return `${n.toLocaleString()}`;
}

function friendlyRunSummary(conf) {
  if (!conf || typeof conf !== "object" || !Object.keys(conf).length) return "";
  const mode = conf.mode;
  if (mode === "add_titles" && Array.isArray(conf.items)) {
    return state.lang === "en"
      ? `Add ${conf.items.length} selected title(s)`
      : `Thêm ${conf.items.length} phim đã chọn`;
  }
  if (mode === "backfill_movies") {
    return state.lang === "en"
      ? `Expand up to ${conf.limit || 50} movies`
      : `Mở rộng tối đa ${conf.limit || 50} phim lẻ`;
  }
  if (mode === "backfill_tv") {
    return state.lang === "en"
      ? `Expand up to ${conf.limit || 50} TV series`
      : `Mở rộng tối đa ${conf.limit || 50} phim bộ`;
  }
  if (mode === "refresh_posters") {
    return state.lang === "en" ? "Refresh original posters" : "Làm mới ảnh poster gốc";
  }
  return "";
}

function stateBadgeHtml(runState) {
  const s = String(runState || "").toLowerCase();
  let cls = "neutral";
  if (s === "success") cls = "success";
  else if (s === "running" || s === "queued" || s === "scheduled") cls = "running";
  else if (s === "failed" || s === "upstream_failed") cls = "failed";
  else if (s === "paused") cls = "paused";
  const dot = cls === "running" ? `<span class="status-dot run"></span>` : "";
  return `<span class="ops-badge ${cls}">${dot}${escHtml(friendlyStateLabel(s))}</span>`;
}

export function stopOpsPolling() {
  if (opsPollTimer) {
    clearTimeout(opsPollTimer);
    opsPollTimer = null;
  }
}

function scheduleOpsPolling(hasActiveRun) {
  stopOpsPolling();
  if (state.activeView !== "data-ops") return;
  opsPollTimer = setTimeout(() => loadDataOps(true), hasActiveRun ? 4000 : 20000);
}

function renderPinBar(data) {
  const bar = document.getElementById("opsPinBar");
  if (!data.admin_pin_required) {
    bar.style.display = "none";
    return;
  }
  bar.style.display = "flex";
  if (data.admin_unlocked) {
    bar.className = "ops-pin-bar";
    bar.innerHTML = `
      <div style="display:flex;align-items:center;gap:8px;color:#86efac;"><span class="status-dot ok"></span><span>${escHtml(t("ops_pin_unlocked"))}</span></div>
      <button class="act-btn" id="opsLockBtn" type="button" style="padding:5px 11px;font-size:0.78rem;">${escHtml(t("ops_pin_lock"))}</button>
    `;
    document.getElementById("opsLockBtn").onclick = () => {
      adminPin = "";
      sessionStorage.removeItem("cinematch_admin_pin");
      loadDataOps();
    };
  } else {
    bar.className = "ops-pin-bar locked";
    bar.innerHTML = `
      <div style="display:flex;align-items:center;gap:8px;color:#fcd34d;"><span class="status-dot warn"></span><span>${escHtml(t("ops_pin_locked"))}</span></div>
      <div style="display:flex;gap:8px;align-items:center;">
        <input id="opsPinInput" type="password" class="ops-input" style="width:170px;padding:6px 10px;" placeholder="${escHtml(t("ops_pin_ph"))}" />
        <button class="act-btn primary" id="opsUnlockBtn" type="button" style="padding:6px 13px;font-size:0.8rem;">${escHtml(t("ops_pin_unlock"))}</button>
      </div>
    `;
    const doUnlock = async () => {
      const val = document.getElementById("opsPinInput").value.trim();
      if (!val) return;
      const res = await fetch("/ops/admin/verify-pin", {
        method: "POST",
        headers: { "X-Admin-Pin": val },
      });
      if (res.ok) {
        adminPin = val;
        sessionStorage.setItem("cinematch_admin_pin", val);
        showToast(t("ops_pin_unlocked"));
        loadDataOps();
      } else {
        showToast(t("ops_pin_invalid"));
      }
    };
    document.getElementById("opsUnlockBtn").onclick = doUnlock;
    document.getElementById("opsPinInput").onkeydown = (e) => { if (e.key === "Enter") doUnlock(); };
  }
}

function renderOpsKpis(data) {
  const cat = data.catalog || {};
  const af = (data.airflow && data.airflow.health) || {};
  const lastAdd = data.latest_movie_added;

  const afHealthy = af.reachable && af.scheduler === "healthy" && af.metadatabase === "healthy";
  const afDot = afHealthy ? "ok" : (af.reachable ? "warn" : "err");
  const afLabel = afHealthy ? t("ops_kpi_af_online") : (af.reachable ? t("ops_kpi_af_degraded") : t("ops_kpi_af_offline"));
  const afSub = af.reachable
    ? (af.scheduler_heartbeat
        ? `${state.lang === "en" ? "Last check" : "Kiểm tra gần nhất"}: <strong>${escHtml(formatRelativeTime(af.scheduler_heartbeat))}</strong>`
        : (state.lang === "en" ? "Ready to sync" : "Sẵn sàng đồng bộ"))
    : (state.lang === "en" ? "Sync service is currently offline" : "Dịch vụ đồng bộ hiện chưa sẵn sàng");

  const listSyncIso = cat.latest_list_sync_at;
  const listStale = !listSyncIso || (Date.now() - new Date(listSyncIso).getTime()) > 48 * 3600 * 1000;

  const totalTitles = Number(cat.total_titles || 0);
  const readyTitles = Number(cat.embedded_titles || 0);
  const readyPct = totalTitles > 0 ? Math.round((readyTitles / totalTitles) * 100) : 0;

  const addValue = lastAdd
    ? `+${Number(lastAdd.rows_out || 0).toLocaleString()} ${state.lang === "en" ? "titles" : "phim"}`
    : t("ops_never");
  const addSub = lastAdd
    ? `${escHtml(friendlyTaskName(lastAdd.task))}<br/>${escHtml(formatLocalDateTime(lastAdd.finished_at))} · <strong>${escHtml(formatRelativeTime(lastAdd.finished_at))}</strong>`
    : "";

  document.getElementById("opsKpiGrid").innerHTML = `
    <div class="ops-kpi">
      <div class="ops-kpi-label"><span class="status-dot ${afDot}"></span>${escHtml(t("ops_kpi_af"))}</div>
      <div class="ops-kpi-value">${escHtml(afLabel)}</div>
      <div class="ops-kpi-sub">${afSub}</div>
    </div>
    <div class="ops-kpi">
      <div class="ops-kpi-label">${escHtml(t("ops_kpi_catalog"))}</div>
      <div class="ops-kpi-value">${totalTitles.toLocaleString()}</div>
      <div class="ops-kpi-sub">
        ${escHtml(t("filter_movies"))}: <strong>${Number(cat.total_movies || 0).toLocaleString()}</strong> · ${escHtml(t("filter_tv"))}: <strong>${Number(cat.total_tv || 0).toLocaleString()}</strong><br/>
        ${escHtml(t("ops_embedded"))}: <strong>${readyPct}%</strong> · ${escHtml(t("badge_now_playing"))}: ${cat.now_playing || 0} · ${escHtml(t("badge_upcoming"))}: ${cat.upcoming || 0}
      </div>
    </div>
    <div class="ops-kpi ${listStale ? "stale" : ""}">
      <div class="ops-kpi-label"><span class="status-dot ${listStale ? "warn" : "ok"}"></span>${escHtml(t("ops_kpi_list_sync"))}</div>
      <div class="ops-kpi-value">${listSyncIso ? escHtml(formatRelativeTime(listSyncIso)) : escHtml(t("ops_never"))}</div>
      <div class="ops-kpi-sub">
        ${listSyncIso ? escHtml(formatLocalDateTime(listSyncIso)) : ""}
        ${listStale ? `<br/><span style="color:#fcd34d;">${escHtml(t("ops_stale_hint"))}</span>` : ""}
      </div>
    </div>
    <div class="ops-kpi">
      <div class="ops-kpi-label">${escHtml(t("ops_kpi_last_add"))}</div>
      <div class="ops-kpi-value">${addValue}</div>
      <div class="ops-kpi-sub">${addSub}</div>
    </div>
  `;
}

function renderAirflowDags(data) {
  const errBox = document.getElementById("opsAirflowError");
  const apiErr = data.airflow && data.airflow.api_error;
  if (apiErr) {
    errBox.style.display = "block";
    errBox.textContent = state.lang === "en"
      ? "Unable to reach the sync engine right now. Please try again in a moment."
      : "Tạm thời không kết nối được tới dịch vụ đồng bộ. Vui lòng thử lại sau giây lát.";
  } else {
    errBox.style.display = "none";
  }

  const grid = document.getElementById("opsDagGrid");
  const allDags = (data.airflow && data.airflow.dags) || [];
  const scheduledDags = allDags.filter(d => d.dag_id !== "catalog_ingest");
  const ingestDag = allDags.find(d => d.dag_id === "catalog_ingest");
  const canAct = !data.admin_pin_required || data.admin_unlocked;

  const ingestBanner = document.getElementById("opsIngestProgress");
  if (ingestDag && ingestDag.latest_run && ["running", "queued"].includes(ingestDag.latest_run.state)) {
    const lr = ingestDag.latest_run;
    const summary = friendlyRunSummary(lr.conf) || friendlyDagName("catalog_ingest");
    ingestBanner.style.display = "block";
    ingestBanner.innerHTML = `
      <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;margin-bottom:8px;">
        <div style="display:flex;align-items:center;gap:10px;">
          ${stateBadgeHtml(lr.state)}
          <strong style="font-size:0.92rem;">${escHtml(summary)}</strong>
        </div>
        <span style="font-size:0.78rem;color:var(--muted);">${escHtml(formatRelativeTime(lr.start_date || lr.logical_date))}</span>
      </div>
      <div class="ops-task-strip">
        ${(ingestDag.active_tasks || []).map(ti => `
          <button type="button" class="ops-task-pill" data-log-dag="catalog_ingest" data-log-run="${escHtml(lr.dag_run_id)}" data-log-task="${escHtml(ti.task_id)}" data-log-try="${ti.try_number || 1}">
            ${stateBadgeHtml(ti.state)} <span>${escHtml(friendlyTaskName(ti.task_id))}</span>
          </button>
        `).join("")}
      </div>
    `;
    ingestBanner.querySelectorAll(".ops-task-pill").forEach(btn => {
      btn.onclick = () => openTaskLogModal(btn.dataset.logDag, btn.dataset.logRun, btn.dataset.logTask, Number(btn.dataset.logTry || 1));
    });
  } else {
    ingestBanner.style.display = "none";
  }

  grid.innerHTML = scheduledDags.map(d => {
    const lr = d.latest_run;
    const isRunning = lr && (lr.state === "running" || lr.state === "queued");
    const pauseBadge = !d.available
      ? `<span class="ops-badge neutral">—</span>`
      : (d.is_paused
          ? `<span class="ops-badge paused">${escHtml(t("ops_status_paused"))}</span>`
          : `<span class="ops-badge success">${escHtml(t("ops_status_active"))}</span>`);

    const taskStrip = (d.active_tasks && d.active_tasks.length)
      ? `<div class="ops-task-strip">
          ${d.active_tasks.map(ti => `
            <button type="button" class="ops-task-pill" data-log-dag="${escHtml(d.dag_id)}" data-log-run="${escHtml(lr.dag_run_id)}" data-log-task="${escHtml(ti.task_id)}" data-log-try="${ti.try_number || 1}">
              ${stateBadgeHtml(ti.state)} <span>${escHtml(friendlyTaskName(ti.task_id))}</span>
            </button>
          `).join("")}
        </div>`
      : "";

    const nextLine = d.next_dagrun_create_after && !d.is_paused
      ? `<div>${escHtml(t("ops_next_run"))}: <strong>${escHtml(formatLocalDateTime(d.next_dagrun_create_after))}</strong> (${escHtml(formatRelativeTime(d.next_dagrun_create_after))})</div>`
      : "";
    const lastLine = lr
      ? `<div>${escHtml(t("ops_last_run"))}: ${stateBadgeHtml(lr.state)} · ${escHtml(formatLocalDateTime(lr.start_date || lr.logical_date))} (${escHtml(formatRelativeTime(lr.start_date || lr.logical_date))})</div>`
      : `<div>${escHtml(t("ops_last_run"))}: <span style="color:var(--muted);">${escHtml(t("ops_never"))}</span></div>`;

    return `
      <div class="ops-dag-card">
        <div class="ops-dag-top">
          <div>
            <div class="ops-dag-title">${escHtml(d.title)}</div>
            <div class="ops-dag-desc">${escHtml(d.description)}</div>
          </div>
          ${pauseBadge}
        </div>
        <div class="ops-dag-meta">
          <div>${escHtml(t("ops_schedule"))}: <strong>${escHtml(friendlySchedule(d.schedule))}</strong></div>
          ${nextLine}
          ${lastLine}
        </div>
        ${taskStrip}
        <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:auto;padding-top:4px;">
          <button type="button" class="act-btn primary ops-trigger-btn" data-dag="${escHtml(d.dag_id)}" ${(!d.available || !canAct || isRunning) ? "disabled" : ""} style="padding:7px 13px;font-size:0.8rem;">${isRunning ? escHtml(t("ops_syncing")) : escHtml(t("ops_sync_now"))}</button>
          <button type="button" class="act-btn ops-pause-btn" data-dag="${escHtml(d.dag_id)}" data-next-paused="${d.is_paused ? "false" : "true"}" ${(!d.available || !canAct) ? "disabled" : ""} style="padding:7px 12px;font-size:0.8rem;">${d.is_paused ? escHtml(t("ops_unpause")) : escHtml(t("ops_pause"))}</button>
          ${lr ? `<button type="button" class="act-btn ops-view-run-btn" data-dag="${escHtml(d.dag_id)}" data-run="${escHtml(lr.dag_run_id)}" style="padding:7px 11px;font-size:0.78rem;">${escHtml(t("ops_view_tasks"))}</button>` : ""}
        </div>
      </div>
    `;
  }).join("");

  grid.querySelectorAll(".ops-trigger-btn").forEach(btn => {
    btn.onclick = () => triggerAirflowDag(btn.dataset.dag, {});
  });
  grid.querySelectorAll(".ops-pause-btn").forEach(btn => {
    btn.onclick = () => toggleAirflowPause(btn.dataset.dag, btn.dataset.nextPaused === "true");
  });
  grid.querySelectorAll(".ops-task-pill").forEach(btn => {
    btn.onclick = () => openTaskLogModal(btn.dataset.logDag, btn.dataset.logRun, btn.dataset.logTask, Number(btn.dataset.logTry || 1));
  });
  grid.querySelectorAll(".ops-view-run-btn").forEach(btn => {
    btn.onclick = () => {
      switchOpsLogTab("airflow");
      expandAirflowRunTasks(btn.dataset.dag, btn.dataset.run);
    };
  });
}

function renderRecentTitles(titles) {
  const wrap = document.getElementById("opsRecentTitles");
  if (!titles || !titles.length) {
    wrap.innerHTML = `<div style="font-size:0.8rem;color:var(--muted);">${escHtml(t("ops_never"))}</div>`;
    return;
  }
  wrap.innerHTML = titles.map(m => `
    <div class="ops-recent-item" data-mid="${m.tmdb_id}">
      ${m.poster_url ? `<img src="${escHtml(m.poster_url)}" alt="" loading="lazy" />` : `<div style="width:34px;height:50px;border-radius:5px;background:#1a1a24;flex-shrink:0;"></div>`}
      <div style="min-width:0;flex:1;">
        <div style="font-size:0.79rem;font-weight:700;color:#fff;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${escHtml(m.title)}</div>
        <div style="font-size:0.7rem;color:var(--muted);">${m.media_type === "tv" ? escHtml(t("filter_tv")) : escHtml(t("filter_movies"))} · ${escHtml(formatRelativeTime(m.fetched_at))}</div>
      </div>
    </div>
  `).join("");
  wrap.querySelectorAll(".ops-recent-item").forEach(el => {
    el.onclick = () => navigateToMovie(Number(el.dataset.mid));
  });
}

function renderOpsLogs(data) {
  const pipeWrap = document.getElementById("opsLogPipelineWrap");
  const logs = data.pipeline_logs || [];
  if (!logs.length) {
    pipeWrap.innerHTML = `<div style="color:var(--muted);font-size:0.85rem;padding:12px 0;">${escHtml(t("ops_never"))}</div>`;
  } else {
    pipeWrap.innerHTML = `
      <div class="ops-table-wrap">
        <table class="ops-table">
          <thead>
            <tr>
              <th>${escHtml(t("ops_col_time"))}</th>
              <th>${escHtml(t("ops_col_task"))}</th>
              <th>${escHtml(t("ops_col_status"))}</th>
              <th>${escHtml(t("ops_col_rows"))}</th>
              <th>${escHtml(t("ops_col_dur"))}</th>
              <th>${escHtml(t("ops_col_msg"))}</th>
            </tr>
          </thead>
          <tbody>
            ${logs.map(r => `
              <tr>
                <td style="white-space:nowrap;">
                  <div>${escHtml(formatLocalDateTime(r.finished_at || r.started_at))}</div>
                  <div style="font-size:0.72rem;color:var(--muted);">${escHtml(formatRelativeTime(r.finished_at || r.started_at))}</div>
                </td>
                <td><strong>${escHtml(friendlyTaskName(r.task))}</strong></td>
                <td>${stateBadgeHtml(r.status)}</td>
                <td style="white-space:nowrap;"><strong style="color:#86efac;">${escHtml(friendlyRowsResult(r))}</strong></td>
                <td style="white-space:nowrap;">${escHtml(formatDurationSec(r.duration_sec))}</td>
                <td style="max-width:340px;color:#cbd5e1;">${escHtml(friendlyPipelineNote(r.task, r.message))}</td>
              </tr>
            `).join("")}
          </tbody>
        </table>
      </div>
    `;
  }

  const afWrap = document.getElementById("opsLogAirflowWrap");
  const dags = (data.airflow && data.airflow.dags) || [];
  const allRuns = [];
  dags.forEach(d => {
    (d.recent_runs || []).forEach(r => {
      allRuns.push({ dag_id: d.dag_id, dag_title: d.title, ...r });
    });
  });
  allRuns.sort((a, b) => new Date(b.start_date || b.logical_date || 0) - new Date(a.start_date || a.logical_date || 0));

  if (!allRuns.length) {
    afWrap.innerHTML = `<div style="color:var(--muted);font-size:0.85rem;padding:12px 0;">${escHtml(t("ops_never"))}</div>`;
  } else {
    afWrap.innerHTML = `
      <div class="ops-table-wrap">
        <table class="ops-table">
          <thead>
            <tr>
              <th>${escHtml(t("ops_col_dag"))}</th>
              <th>${escHtml(t("ops_col_type"))}</th>
              <th>${escHtml(t("ops_col_status"))}</th>
              <th>${escHtml(t("ops_col_time"))}</th>
              <th>${escHtml(t("ops_col_dur"))}</th>
              <th>${escHtml(t("ops_col_actions"))}</th>
            </tr>
          </thead>
          <tbody>
            ${allRuns.slice(0, 20).map((r, idx) => {
              const startMs = r.start_date ? new Date(r.start_date).getTime() : null;
              const endMs = r.end_date ? new Date(r.end_date).getTime() : null;
              const durSec = (startMs && endMs) ? (endMs - startMs) / 1000 : null;
              const subNote = friendlyRunSummary(r.conf);
              const rowKey = `af-run-tasks-${idx}`;
              return `
                <tr>
                  <td>
                    <strong>${escHtml(friendlyDagName(r.dag_id))}</strong>
                    ${subNote ? `<div style="font-size:0.74rem;color:#93c5fd;margin-top:2px;">${escHtml(subNote)}</div>` : ""}
                  </td>
                  <td><span class="ops-badge neutral">${escHtml(friendlyRunType(r.run_type))}</span></td>
                  <td>${stateBadgeHtml(r.state)}</td>
                  <td style="white-space:nowrap;">
                    <div>${escHtml(formatLocalDateTime(r.start_date || r.logical_date))}</div>
                    <div style="font-size:0.72rem;color:var(--muted);">${escHtml(formatRelativeTime(r.start_date || r.logical_date))}</div>
                  </td>
                  <td style="white-space:nowrap;">${escHtml(formatDurationSec(durSec))}</td>
                  <td>
                    <button type="button" class="act-btn ops-expand-tasks-btn" data-dag="${escHtml(r.dag_id)}" data-run="${escHtml(r.dag_run_id)}" data-target="${rowKey}" style="padding:5px 10px;font-size:0.75rem;">${escHtml(t("ops_view_tasks"))}</button>
                    <div id="${rowKey}" class="ops-task-strip" style="margin-top:6px;"></div>
                  </td>
                </tr>
              `;
            }).join("")}
          </tbody>
        </table>
      </div>
    `;
    afWrap.querySelectorAll(".ops-expand-tasks-btn").forEach(btn => {
      btn.onclick = () => loadRunTasksInto(btn.dataset.dag, btn.dataset.run, document.getElementById(btn.dataset.target));
    });
  }
}

async function loadRunTasksInto(dagId, runId, container) {
  if (!container) return;
  container.innerHTML = `<span style="font-size:0.74rem;color:var(--muted);">${state.lang === "en" ? "Loading..." : "Đang tải..."}</span>`;
  try {
    const res = await fetch(`/ops/airflow/dags/${encodeURIComponent(dagId)}/runs/${encodeURIComponent(runId)}/tasks`);
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Error");
    container.innerHTML = (data.tasks || []).map(ti => `
      <button type="button" class="ops-task-pill" data-log-dag="${escHtml(dagId)}" data-log-run="${escHtml(runId)}" data-log-task="${escHtml(ti.task_id)}" data-log-try="${ti.try_number || 1}">
        ${stateBadgeHtml(ti.state)} <span>${escHtml(friendlyTaskName(ti.task_id))}</span> <span style="color:var(--muted);">(${escHtml(formatDurationSec(ti.duration))})</span>
      </button>
    `).join("");
    container.querySelectorAll(".ops-task-pill").forEach(p => {
      p.onclick = () => openTaskLogModal(p.dataset.logDag, p.dataset.logRun, p.dataset.logTask, Number(p.dataset.logTry || 1));
    });
  } catch (err) {
    container.innerHTML = `<span style="font-size:0.74rem;color:#fca5a5;">${escHtml(err.message)}</span>`;
  }
}

function expandAirflowRunTasks(dagId, runId) {
  const btn = document.querySelector(`.ops-expand-tasks-btn[data-dag="${CSS.escape(dagId)}"][data-run="${CSS.escape(runId)}"]`);
  if (btn) {
    btn.scrollIntoView({ behavior: "smooth", block: "center" });
    btn.click();
  }
}

function switchOpsLogTab(tab) {
  opsActiveLogTab = tab;
  document.querySelectorAll("#opsLogTabs .top-tab").forEach(b => b.classList.toggle("active", b.dataset.logtab === tab));
  document.getElementById("opsLogPipelineWrap").style.display = tab === "pipeline" ? "block" : "none";
  document.getElementById("opsLogAirflowWrap").style.display = tab === "airflow" ? "block" : "none";
}

async function openTaskLogModal(dagId, runId, taskId, tryNumber = 1) {
  opsActiveLogContext = { dagId, runId, taskId, tryNumber };
  document.getElementById("logModalTitle").textContent = `${friendlyDagName(dagId)} › ${friendlyTaskName(taskId)}`;
  document.getElementById("logModalSub").textContent = state.lang === "en" ? "Detailed execution log" : "Nhật ký chi tiết quá trình chạy";
  document.getElementById("logModalBody").textContent = state.lang === "en" ? "Loading log..." : "Đang tải nhật ký...";
  document.getElementById("logModal").classList.add("open");
  try {
    const res = await fetch(
      `/ops/airflow/dags/${encodeURIComponent(dagId)}/runs/${encodeURIComponent(runId)}/tasks/${encodeURIComponent(taskId)}/log?try_number=${tryNumber}`,
      { headers: adminHeaders() }
    );
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    document.getElementById("logModalBody").textContent = data.log || (state.lang === "en" ? "(No log output yet)" : "(Chưa có nội dung nhật ký)");
  } catch (err) {
    document.getElementById("logModalBody").textContent = `${state.lang === "en" ? "Unable to load log" : "Không tải được nhật ký"}: ${err.message}`;
  }
}

function closeLogModal() {
  document.getElementById("logModal").classList.remove("open");
}

export async function loadDataOps(isBackgroundPoll = false) {
  try {
    const res = await fetch(`/ops/status?lang=${state.lang}`, { headers: adminHeaders() });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Failed loading status");
    opsLastStatusData = data;

    let hasActiveRun = false;
    let catalogIngestFinished = false;
    let catalogIngestRunning = false;
    (data.airflow && data.airflow.dags || []).forEach(d => {
      const lr = d.latest_run;
      const curState = lr ? `${lr.dag_run_id}:${lr.state}` : "";
      const prevState = opsPrevRunStates[d.dag_id] || "";
      if (lr && (lr.state === "running" || lr.state === "queued")) {
        hasActiveRun = true;
        if (d.dag_id === "catalog_ingest") catalogIngestRunning = true;
      }
      if (isBackgroundPoll && prevState && lr && prevState.startsWith(lr.dag_run_id + ":") && prevState !== curState && lr.state === "success") {
        showToast(I18N[state.lang].ops_sync_done(friendlyDagName(d.dag_id)));
        if (d.dag_id === "catalog_ingest" || d.dag_id === "tmdb_daily") {
          catalogIngestFinished = true;
        }
      }
      if (curState) opsPrevRunStates[d.dag_id] = curState;
    });

    if (!catalogIngestRunning && pendingIngestKeys.size > 0) {
      pendingIngestKeys.clear();
      catalogIngestFinished = true;
    }

    document.getElementById("opsLastRefresh").textContent =
      `${state.lang === "en" ? "Updated" : "Cập nhật lúc"} ${formatLocalDateTime(data.server_time)}`;

    renderPinBar(data);
    renderOpsKpis(data);
    renderAirflowDags(data);
    renderRecentTitles(data.latest_titles || []);
    renderOpsLogs(data);
    if (!lastTmdbResults && !document.getElementById("tmdbSearchInput").value.trim()) {
      renderTmdbEmptyState();
    } else if (catalogIngestFinished && document.getElementById("tmdbSearchInput").value.trim()) {
      searchTmdbForIngest(true);
    } else if (lastTmdbResults && !isBackgroundPoll) {
      renderTmdbResults(lastTmdbResults, tmdbLastQuery);
    }

    const canAct = !data.admin_pin_required || data.admin_unlocked;
    document.getElementById("bfRunBtn").disabled = !canAct;
    document.getElementById("opsRefreshPostersBtn").disabled = !canAct;

    scheduleOpsPolling(hasActiveRun);
  } catch (err) {
    if (!isBackgroundPoll) showToast(err.message);
    scheduleOpsPolling(false);
  }
}

async function triggerAirflowDag(dagId, conf = {}) {
  try {
    const res = await fetch(`/ops/airflow/dags/${encodeURIComponent(dagId)}/trigger`, {
      method: "POST",
      headers: adminHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({ conf, unpause_if_paused: true }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    const label = friendlyRunSummary(conf) || friendlyDagName(dagId);
    showToast(I18N[state.lang].ops_triggered(label));
    loadDataOps();
  } catch (err) {
    showToast(err.message);
  }
}

async function toggleAirflowPause(dagId, isPaused) {
  try {
    const res = await fetch(`/ops/airflow/dags/${encodeURIComponent(dagId)}/pause`, {
      method: "POST",
      headers: adminHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({ is_paused: isPaused }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    showToast(`${friendlyDagName(dagId)}: ${data.is_paused ? t("ops_status_paused") : t("ops_status_active")}`);
    loadDataOps();
  } catch (err) {
    showToast(err.message);
  }
}

function renderTmdbSelectedBar() {
  const bar = document.getElementById("tmdbSelectedBar");
  const pills = document.getElementById("tmdbSelectedPills");
  const btn = document.getElementById("tmdbIngestSelBtn");
  if (tmdbSelectedMap.size === 0) {
    bar.style.display = "none";
    return;
  }
  bar.style.display = "flex";
  btn.textContent = I18N[state.lang].ops_ingest_sel(tmdbSelectedMap.size);
  pills.innerHTML = "";
  tmdbSelectedMap.forEach((item, key) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "chip active";
    b.textContent = `${item.title} (${item.media_type === "tv" ? "TV" : "Movie"}) ×`;
    b.onclick = () => {
      tmdbSelectedMap.delete(key);
      renderTmdbSelectedBar();
      renderTmdbResults(lastTmdbResults || []);
    };
    pills.appendChild(b);
  });
}

function renderTmdbEmptyState() {
  lastTmdbResults = null;
  tmdbLastQuery = "";
  const meta = document.getElementById("tmdbResultsMeta");
  if (meta) { meta.style.display = "none"; meta.innerHTML = ""; }
  const wrap = document.getElementById("tmdbSearchResults");
  if (!wrap) return;
  const samples = ["Interstellar", "Oppenheimer", "Dune", "Breaking Bad", "Parasite"];
  wrap.innerHTML = `
    <div class="tmdb-empty-state">
      <div class="tmdb-empty-icon">
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/></svg>
      </div>
      <div class="tmdb-empty-title">${escHtml(t("ops_tmdb_empty_title"))}</div>
      <div class="tmdb-empty-desc">${escHtml(t("ops_tmdb_empty_desc"))}</div>
      <div class="tmdb-quick-chips">
        ${samples.map(s => `<button type="button" class="chip tmdb-sample-chip" data-q="${escHtml(s)}">${escHtml(s)}</button>`).join("")}
      </div>
    </div>
  `;
  wrap.querySelectorAll(".tmdb-sample-chip").forEach(btn => {
    btn.onclick = () => {
      const inp = document.getElementById("tmdbSearchInput");
      inp.value = btn.dataset.q;
      syncTmdbClearBtn();
      searchTmdbForIngest();
    };
  });
}

function syncTmdbClearBtn() {
  const inp = document.getElementById("tmdbSearchInput");
  const btn = document.getElementById("tmdbSearchClearBtn");
  if (btn && inp) btn.classList.toggle("visible", inp.value.trim().length > 0);
}

function clearTmdbSearch() {
  if (tmdbSearchAbortCtrl) {
    tmdbSearchAbortCtrl.abort();
    tmdbSearchAbortCtrl = null;
  }
  const inp = document.getElementById("tmdbSearchInput");
  if (inp) inp.value = "";
  syncTmdbClearBtn();
  renderTmdbEmptyState();
}

function renderTmdbResults(items, queryText = tmdbLastQuery) {
  lastTmdbResults = items;
  tmdbLastQuery = queryText;
  const meta = document.getElementById("tmdbResultsMeta");
  const wrap = document.getElementById("tmdbSearchResults");
  if (meta) {
    meta.style.display = "flex";
    meta.innerHTML = `
      <span>${escHtml(I18N[state.lang].ops_tmdb_results_count(items.length, queryText))}</span>
      <button type="button" id="tmdbMetaClearBtn" style="background:none;border:none;color:#f87171;font-size:0.77rem;font-weight:600;cursor:pointer;padding:0;">${escHtml(t("ops_tmdb_clear_res"))}</button>
    `;
    document.getElementById("tmdbMetaClearBtn").onclick = clearTmdbSearch;
  }
  if (!items.length) {
    wrap.innerHTML = `
      <div class="tmdb-empty-state">
        <div class="tmdb-empty-title">${escHtml(t("ops_no_tmdb_res"))}</div>
        <div class="tmdb-empty-desc">${state.lang === "en" ? "Try another title or switch between Movies and TV Series." : "Hãy thử từ khóa khác hoặc chuyển đổi giữa Phim lẻ và Phim bộ."}</div>
      </div>
    `;
    return;
  }
  wrap.innerHTML = items.map(it => {
    const key = `${it.media_type}:${it.tmdb_id}`;
    const isPending = !it.in_catalog && (Boolean(it.is_pending) || pendingIngestKeys.has(key));
    const isSel = !it.in_catalog && !isPending && tmdbSelectedMap.has(key);
    const year = it.release_date ? it.release_date.slice(0, 4) : "—";
    const typeLabel = it.media_type === "tv" ? t("filter_tv") : t("filter_movies");
    let actionHtml = "";
    if (it.in_catalog) {
      actionHtml = `<button type="button" class="act-btn tmdb-open-cat" data-cid="${it.catalog_tmdb_id}" style="padding:6px 10px;font-size:0.76rem;border-color:rgba(34,197,94,0.45);color:#86efac;">✓ ${escHtml(t("ops_in_catalog"))}</button>`;
    } else if (isPending) {
      actionHtml = `<span class="ops-badge running" style="padding:6px 11px;font-size:0.74rem;"><span class="status-dot run"></span>${escHtml(t("ops_adding_now"))}</span>`;
    } else {
      actionHtml = `<div style="display:flex;gap:6px;flex-shrink:0;">
          <button type="button" class="act-btn tmdb-toggle-sel ${isSel ? "primary" : ""}" data-key="${escHtml(key)}" style="padding:6px 10px;font-size:0.76rem;">${escHtml(isSel ? t("ops_selected") : t("ops_select_add"))}</button>
          <button type="button" class="act-btn primary tmdb-add-now" data-tid="${it.tmdb_id}" data-mt="${it.media_type}" style="padding:6px 10px;font-size:0.76rem;">${escHtml(t("ops_add_one"))}</button>
        </div>`;
    }
    return `
      <div class="tmdb-row ${isSel ? "selected" : ""}">
        ${it.poster_url ? `<img src="${escHtml(it.poster_url)}" alt="" loading="lazy" />` : `<div style="width:42px;height:62px;border-radius:6px;background:#1a1a24;flex-shrink:0;"></div>`}
        <div class="tmdb-row-info">
          <div class="tmdb-row-title">${escHtml(it.title)}</div>
          <div class="tmdb-row-sub">
            <span class="ops-badge neutral">${escHtml(typeLabel)}</span>
            <span>${escHtml(year)}</span>
            ${it.vote_average ? `<span>★ ${it.vote_average}</span>` : ""}
          </div>
          ${it.overview ? `<div style="font-size:0.74rem;color:var(--muted);margin-top:4px;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;">${escHtml(it.overview)}</div>` : ""}
        </div>
        ${actionHtml}
      </div>
    `;
  }).join("");

  const byKey = new Map(items.map(it => [`${it.media_type}:${it.tmdb_id}`, it]));
  wrap.querySelectorAll(".tmdb-open-cat").forEach(b => {
    b.onclick = () => navigateToMovie(Number(b.dataset.cid));
  });
  wrap.querySelectorAll(".tmdb-toggle-sel").forEach(b => {
    b.onclick = () => {
      const k = b.dataset.key;
      if (tmdbSelectedMap.has(k)) tmdbSelectedMap.delete(k);
      else if (byKey.has(k)) tmdbSelectedMap.set(k, byKey.get(k));
      renderTmdbSelectedBar();
      renderTmdbResults(items);
    };
  });
  wrap.querySelectorAll(".tmdb-add-now").forEach(b => {
    b.onclick = () => ingestSelectedTitles([{ tmdb_id: Number(b.dataset.tid), media_type: b.dataset.mt }]);
  });
}

async function searchTmdbForIngest(silent = false) {
  const q = document.getElementById("tmdbSearchInput").value.trim();
  syncTmdbClearBtn();
  if (!q) {
    renderTmdbEmptyState();
    return;
  }
  if (tmdbSearchAbortCtrl) tmdbSearchAbortCtrl.abort();
  tmdbSearchAbortCtrl = new AbortController();
  const mt = document.getElementById("tmdbSearchType").value;
  const meta = document.getElementById("tmdbResultsMeta");
  const wrap = document.getElementById("tmdbSearchResults");
  if (!silent) {
    if (meta) meta.style.display = "none";
    wrap.innerHTML = `<div class="tmdb-empty-state"><div class="tmdb-empty-desc">${state.lang === "en" ? "Searching..." : "Đang tìm kiếm..."}</div></div>`;
  }
  try {
    const res = await fetch(`/ops/tmdb/search?q=${encodeURIComponent(q)}&media_type=${mt}&lang=${state.lang}`, {
      signal: tmdbSearchAbortCtrl.signal,
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    if (!document.getElementById("tmdbSearchInput").value.trim()) {
      renderTmdbEmptyState();
      return;
    }
    (data.items || []).forEach(it => {
      const k = `${it.media_type}:${it.tmdb_id}`;
      if (it.in_catalog) pendingIngestKeys.delete(k);
    });
    renderTmdbResults(data.items || [], q);
  } catch (err) {
    if (err && err.name === "AbortError") return;
    if (!silent) {
      wrap.innerHTML = `<div class="tmdb-empty-state"><div style="color:#fca5a5;font-size:0.84rem;">${escHtml(err.message)}</div></div>`;
    }
  }
}

async function ingestSelectedTitles(itemsList) {
  if (!itemsList.length) return;
  const keys = itemsList.map(it => `${it.media_type}:${it.tmdb_id}`);
  keys.forEach(k => {
    pendingIngestKeys.add(k);
    tmdbSelectedMap.delete(k);
  });
  renderTmdbSelectedBar();
  if (lastTmdbResults) renderTmdbResults(lastTmdbResults, tmdbLastQuery);

  try {
    const res = await fetch("/ops/ingest/titles", {
      method: "POST",
      headers: adminHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({ items: itemsList }),
    });
    const data = await res.json();
    if (res.status === 409) {
      keys.forEach(k => pendingIngestKeys.delete(k));
      const msg = data.detail === "already_pending" ? t("ops_already_pending") : t("ops_already_exists");
      showToast(msg);
      if (document.getElementById("tmdbSearchInput").value.trim()) searchTmdbForIngest(true);
      return;
    }
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    const addedCount = Number(data.count || itemsList.length);
    const label = state.lang === "en" ? `Add ${addedCount} title(s)` : `Thêm ${addedCount} phim đã chọn`;
    showToast(I18N[state.lang].ops_triggered(label));
    loadDataOps();
  } catch (err) {
    keys.forEach(k => pendingIngestKeys.delete(k));
    if (lastTmdbResults) renderTmdbResults(lastTmdbResults, tmdbLastQuery);
    showToast(err.message);
  }
}

async function runBatchBackfill() {
  const media_type = document.getElementById("bfMediaType").value;
  const limit = Math.max(1, Math.min(500, Number(document.getElementById("bfLimit").value || 50)));
  const pages = Math.min(50, Math.max(8, Math.ceil(limit / 12)));
  try {
    const res = await fetch("/ops/ingest/backfill", {
      method: "POST",
      headers: adminHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({ media_type, limit, pages }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    const label = friendlyRunSummary({ mode: media_type === "tv" ? "backfill_tv" : "backfill_movies", limit });
    showToast(I18N[state.lang].ops_triggered(label));
    loadDataOps();
  } catch (err) {
    showToast(err.message);
  }
}

export function initDataOps() {
  document.getElementById("opsRefreshBtn").onclick = () => loadDataOps();
  document.getElementById("opsRefreshPostersBtn").onclick = () => triggerAirflowDag("catalog_ingest", { mode: "refresh_posters" });
  document.getElementById("tmdbSearchBtn").onclick = () => searchTmdbForIngest();
  document.getElementById("tmdbSearchClearBtn").onclick = clearTmdbSearch;
  document.getElementById("tmdbSearchInput").oninput = () => {
    syncTmdbClearBtn();
    if (!document.getElementById("tmdbSearchInput").value.trim()) {
      clearTmdbSearch();
    }
  };
  document.getElementById("tmdbSearchInput").onkeydown = (e) => {
    if (e.key === "Enter") searchTmdbForIngest();
    if (e.key === "Escape") clearTmdbSearch();
  };
  document.getElementById("tmdbSearchType").onchange = () => {
    if (document.getElementById("tmdbSearchInput").value.trim()) searchTmdbForIngest();
  };
  document.getElementById("tmdbClearSelBtn").onclick = () => {
    tmdbSelectedMap.clear();
    renderTmdbSelectedBar();
    if (lastTmdbResults) renderTmdbResults(lastTmdbResults);
  };
  document.getElementById("tmdbIngestSelBtn").onclick = () => {
    const list = Array.from(tmdbSelectedMap.values()).map(it => ({ tmdb_id: it.tmdb_id, media_type: it.media_type }));
    ingestSelectedTitles(list);
  };
  document.querySelectorAll(".bf-preset").forEach(btn => {
    btn.onclick = () => {
      document.getElementById("bfLimit").value = btn.dataset.val;
      document.querySelectorAll(".bf-preset").forEach(b => b.classList.toggle("active", b === btn));
    };
  });
  document.getElementById("bfLimit").oninput = (e) => {
    document.querySelectorAll(".bf-preset").forEach(b => b.classList.toggle("active", b.dataset.val === String(e.target.value)));
  };
  document.getElementById("bfRunBtn").onclick = runBatchBackfill;
  document.querySelectorAll("#opsLogTabs .top-tab").forEach(btn => {
    btn.onclick = () => switchOpsLogTab(btn.dataset.logtab);
  });
  document.getElementById("closeLogBtn").onclick = closeLogModal;
  document.getElementById("logModal").onclick = (e) => { if (e.target.id === "logModal") closeLogModal(); };
  document.getElementById("refreshLogBtn").onclick = () => {
    if (opsActiveLogContext) {
      openTaskLogModal(opsActiveLogContext.dagId, opsActiveLogContext.runId, opsActiveLogContext.taskId, opsActiveLogContext.tryNumber);
    }
  };
}
