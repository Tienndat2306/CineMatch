import {
  fetchLibrary,
  fetchPreferences,
  loadGenrePickers,
  navigateToMovie,
  state,
  t,
  updateLibraryTabLabels,
} from "./state.js";
import { initDataOps, loadDataOps, stopOpsPolling } from "./tabs/data_ops.js";
import { initDetail, loadMovieDetail } from "./tabs/detail.js";
import { initExplore, loadExplore, loadExploreGenres, renderExpPersonPill } from "./tabs/explore.js";
import { initForYou, loadForYou } from "./tabs/for_you.js";
import { initHome, loadCatalog } from "./tabs/home.js";
import { initLibrary, renderLibrary } from "./tabs/library.js";
import { initSettings, loadOpsStats } from "./tabs/settings.js";

function applyLanguage() {
  document.documentElement.lang = state.lang;
  localStorage.setItem("cinematch_lang", state.lang);
  document.querySelectorAll("[data-i18n]").forEach(el => {
    const key = el.getAttribute("data-i18n");
    if (typeof t(key) === "string") el.textContent = t(key);
  });
  document.getElementById("searchInput").placeholder = t("search_placeholder");
  const pInp = document.getElementById("personSearchInput");
  if (pInp) pInp.placeholder = t("person_placeholder");
  const etInp = document.getElementById("expTitleInput");
  if (etInp) etInp.placeholder = t("exp_title_ph");
  const epInp = document.getElementById("expPersonInput");
  if (epInp) epInp.placeholder = t("exp_person_ph");
  const syncInp = document.getElementById("syncCodeInput");
  if (syncInp) syncInp.placeholder = t("set_sync_placeholder");
  const tmdbInp = document.getElementById("tmdbSearchInput");
  if (tmdbInp) tmdbInp.placeholder = t("ops_tmdb_ph");
  document.getElementById("railHome").setAttribute("data-tooltip", t("nav_home"));
  document.getElementById("railExplore").setAttribute("data-tooltip", t("nav_explore"));
  document.getElementById("railForYou").setAttribute("data-tooltip", t("nav_for_you"));
  document.getElementById("railLibrary").setAttribute("data-tooltip", t("nav_library"));
  document.getElementById("railDataOps").setAttribute("data-tooltip", t("nav_data_ops"));
  document.getElementById("railSettings").setAttribute("data-tooltip", t("nav_settings"));
  document.querySelectorAll(".lang-btn").forEach(b => b.classList.toggle("active", b.dataset.lang === state.lang));
  document.getElementById("setLangVi").classList.toggle("primary", state.lang === "vi");
  document.getElementById("setLangEn").classList.toggle("primary", state.lang === "en");
  updateLibraryTabLabels();
  Promise.all([fetchLibrary(), fetchPreferences()]).then(() => {
    if (state.activeView === "home") loadCatalog();
    if (state.activeView === "explore") { loadExploreGenres(); loadExplore(); }
    if (state.activeView === "for-you") { loadGenrePickers(); loadForYou(); }
    if (state.activeView === "library") renderLibrary();
    if (state.activeView === "data-ops") loadDataOps();
    if (state.activeView === "detail" && state.currentMovieId) loadMovieDetail(state.currentMovieId);
    if (state.activeView === "settings") { loadGenrePickers(); loadOpsStats(); }
  });
}

function switchView(viewName) {
  if (viewName !== "detail") state.previousView = viewName;
  state.activeView = viewName;
  if (viewName !== "data-ops") stopOpsPolling();
  document.querySelectorAll(".view").forEach(v => v.classList.remove("active"));
  document.getElementById(`view-${viewName}`).classList.add("active");

  document.querySelectorAll("[data-nav]").forEach(b => {
    b.classList.toggle("active", b.getAttribute("data-nav") === viewName);
  });
  window.scrollTo({ top: 0, behavior: "smooth" });

  if (viewName === "home") loadCatalog();
  if (viewName === "explore") { loadExploreGenres(); renderExpPersonPill(); loadExplore(); }
  if (viewName === "for-you") { loadGenrePickers(); loadForYou(); }
  if (viewName === "library") renderLibrary();
  if (viewName === "data-ops") loadDataOps();
  if (viewName === "settings") { loadGenrePickers(); loadOpsStats(); }
}

function handleHashChange() {
  const h = location.hash || "#home";
  if (h.startsWith("#movie/")) {
    const id = Number(h.slice(7));
    if (id) {
      switchView("detail");
      loadMovieDetail(id);
      return;
    }
  }
  const target = h.replace("#", "");
  if (["home", "explore", "for-you", "library", "data-ops", "settings"].includes(target)) {
    switchView(target);
  } else {
    switchView("home");
  }
}

// Global navigation & language switcher
document.querySelectorAll("[data-nav]").forEach(btn => {
  btn.onclick = () => { location.hash = "#" + btn.getAttribute("data-nav"); };
});
document.getElementById("brandHome").onclick = () => { location.hash = "#home"; };
document.querySelectorAll(".lang-btn").forEach(btn => {
  btn.onclick = () => { state.lang = btn.dataset.lang; applyLanguage(); };
});

// Live Search -> goes directly to Movie Detail Page
const searchInput = document.getElementById("searchInput");
const searchDropdown = document.getElementById("searchDropdown");
let searchTimer = null;
async function doSearch(q) {
  const res = await fetch(`/movies/search?q=${encodeURIComponent(q)}&limit=8&lang=${state.lang}`);
  const data = await res.json();
  searchDropdown.innerHTML = "";
  if (!data.items.length) { searchDropdown.style.display = "none"; return; }
  data.items.forEach(m => {
    const div = document.createElement("div");
    div.className = "dropdown-item";
    const year = m.release_date ? m.release_date.slice(0, 4) : "";
    const score = m.imdb_rating ? `IMDb ${m.imdb_rating.toFixed(1)}` : (m.vote_average ? `TMDB ${m.vote_average.toFixed(1)}` : "");
    div.innerHTML = `
      <img src="${m.poster_url || ""}" alt="" />
      <div>
        <div style="font-weight:600;font-size:0.88rem;color:#fff">${m.title}</div>
        <div style="font-size:0.76rem;color:#9ca3af">${year}${score ? " · " + score : ""}</div>
      </div>
    `;
    div.onclick = () => {
      searchInput.value = "";
      searchDropdown.style.display = "none";
      navigateToMovie(m.tmdb_id);
    };
    searchDropdown.appendChild(div);
  });
  searchDropdown.style.display = "block";
}
searchInput.addEventListener("focus", () => doSearch(searchInput.value));
searchInput.addEventListener("input", () => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => doSearch(searchInput.value), 180);
});
document.addEventListener("click", (e) => {
  if (!e.target.closest(".search-box")) {
    searchDropdown.style.display = "none";
    const pd = document.getElementById("personSearchDropdown");
    if (pd) pd.style.display = "none";
    const epd = document.getElementById("expPersonDropdown");
    if (epd) epd.style.display = "none";
  }
});

// Initialize all tabs
initHome();
initExplore();
initForYou();
initLibrary();
initSettings({ onLanguageChange: applyLanguage });
initDataOps();
initDetail();

window.addEventListener("hashchange", handleHashChange);

// Boot
(async () => {
  await fetchLibrary();
  applyLanguage();
  handleHashChange();
})();
