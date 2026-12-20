import { I18N } from "./i18n.js";

const urlParams = new URLSearchParams(location.search);

export const state = {
  lang: urlParams.get("lang") || localStorage.getItem("cinematch_lang") || "vi",
  sessionId: urlParams.get("session") || localStorage.getItem("cinematch_session_id") || crypto.randomUUID(),
  libraryState: {
    favorite: new Set(),
    watchlist: new Set(),
    watched: new Set(),
    data: { favorite: [], watchlist: [], watched: [] },
  },
  activeView: "home",
  previousView: "home",
  activeLibTab: "favorite",
  currentMovieId: null,
  fySelectedGenres: new Set(),
  fySelectedPeople: new Map(),
  fyLastRequestId: null,
  onForYouRefresh: null,
  onDetailButtonsSync: null,
};

localStorage.setItem("cinematch_session_id", state.sessionId);

export const t = (key) => (I18N[state.lang] && I18N[state.lang][key]) || I18N.vi[key] || key;

export function showToast(msg) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.classList.add("show");
  clearTimeout(showToast._t);
  showToast._t = setTimeout(() => el.classList.remove("show"), 2600);
}

export function navigateToMovie(tmdbId) {
  location.hash = `#movie/${tmdbId}`;
}

export function updateLibraryTabLabels() {
  document.getElementById("tabFav").textContent = `${t("lib_fav")} (${state.libraryState.favorite.size})`;
  document.getElementById("tabWatchlist").textContent = `${t("lib_watchlist")} (${state.libraryState.watchlist.size})`;
  document.getElementById("tabWatched").textContent = `${t("lib_watched")} (${state.libraryState.watched.size})`;
}

export function updateLibraryBadge() {
  const total = new Set([
    ...state.libraryState.favorite,
    ...state.libraryState.watchlist,
    ...state.libraryState.watched,
  ]).size;
  const badge = document.getElementById("railLibBadge");
  badge.textContent = String(total);
  badge.classList.toggle("visible", total > 0);
  updateLibraryTabLabels();
}

export async function fetchPreferences() {
  const res = await fetch(`/preferences/${state.sessionId}`);
  const data = await res.json();
  state.fySelectedGenres = new Set(data.favorite_genres || []);
  state.fySelectedPeople = new Map();
  (data.favorite_people_items || []).forEach(p => state.fySelectedPeople.set(Number(p.person_id), p));
  renderPeoplePills();
}

export async function savePreferences(toastKey = "toast_genres_saved") {
  await fetch("/preferences", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      session_id: state.sessionId,
      favorite_genres: Array.from(state.fySelectedGenres),
      favorite_people: Array.from(state.fySelectedPeople.keys()),
    }),
  });
  showToast(t(toastKey));
}

export async function toggleFavoritePerson(person) {
  const pid = Number(person.person_id);
  if (state.fySelectedPeople.has(pid)) {
    state.fySelectedPeople.delete(pid);
  } else {
    state.fySelectedPeople.set(pid, person);
  }
  renderPeoplePills();
  await savePreferences("toast_people_saved");
  if (state.activeView === "for-you" && state.onForYouRefresh) state.onForYouRefresh();
  if (state.activeView === "detail" && state.currentMovieId) {
    document.querySelectorAll("[data-person-id]").forEach(btn => {
      btn.classList.toggle("active", state.fySelectedPeople.has(Number(btn.getAttribute("data-person-id"))));
    });
  }
}

export function renderPeoplePills() {
  ["fyPeoplePills", "settingsPeoplePills"].forEach(id => {
    const wrap = document.getElementById(id);
    if (!wrap) return;
    wrap.innerHTML = "";
    state.fySelectedPeople.forEach(p => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "chip active";
      btn.textContent = `${p.person_name} ×`;
      btn.onclick = () => toggleFavoritePerson(p);
      wrap.appendChild(btn);
    });
  });
}

export async function fetchLibrary() {
  const res = await fetch(`/library/${state.sessionId}?lang=${state.lang}`);
  const data = await res.json();
  state.libraryState.favorite = new Set(data.ids.favorite || []);
  state.libraryState.watchlist = new Set(data.ids.watchlist || []);
  state.libraryState.watched = new Set(data.ids.watched || []);
  state.libraryState.data = data;
  updateLibraryBadge();
}

export async function toggleLibraryStatus(tmdbId, status) {
  const active = !state.libraryState[status].has(tmdbId);
  await fetch("/library", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ session_id: state.sessionId, tmdb_id: tmdbId, status, active }),
  });
  await fetchLibrary();
  showToast(t("toast_saved"));
  if (state.activeView === "detail" && state.currentMovieId === tmdbId && state.onDetailButtonsSync) {
    state.onDetailButtonsSync(tmdbId);
  }
}

export async function sendFeedback(tmdbId, eventType, position, btnEl) {
  if (!state.fyLastRequestId) return;
  await fetch("/feedback", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      session_id: state.sessionId,
      request_id: state.fyLastRequestId,
      tmdb_id: tmdbId,
      event_type: eventType,
      position,
    }),
  });
  if (eventType === "dislike") {
    showToast(t("toast_disliked"));
    if (state.onForYouRefresh) await state.onForYouRefresh();
    return;
  }
  if (btnEl) btnEl.classList.add("voted");
  showToast(t("toast_feedback"));
}

export function createPosterCard(m, isRec = false) {
  const card = document.createElement("article");
  card.className = "poster-card";

  const badgeHtml = m.showing_status === "now_playing"
    ? `<span class="status-pill now_playing">${t("badge_now_playing")}</span>`
    : m.showing_status === "upcoming"
      ? `<span class="status-pill upcoming">${t("badge_upcoming")} ${m.release_date ? m.release_date.slice(8, 10) + "/" + m.release_date.slice(5, 7) : ""}</span>`
      : "";

  const rating = m.imdb_rating
    ? `IMDb ${m.imdb_rating.toFixed(1)}`
    : (m.vote_average ? `TMDB ${m.vote_average.toFixed(1)}` : "");
  const year = m.release_date ? m.release_date.slice(0, 4) : "";

  const marks = [];
  if (state.libraryState.favorite.has(m.tmdb_id)) marks.push(`<span class="mark-dot fav">${t("lib_fav")}</span>`);
  if (state.libraryState.watchlist.has(m.tmdb_id)) marks.push(`<span class="mark-dot saved">${t("lib_watchlist")}</span>`);
  if (state.libraryState.watched.has(m.tmdb_id)) marks.push(`<span class="mark-dot watched">${t("lib_watched")}</span>`);

  const fbHtml = isRec ? `
    <div class="card-feedback">
      <button type="button" class="fb-btn like-btn ${m.liked ? "voted" : ""}" aria-label="Like">
        <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M7 10v12"/><path d="M15 5.88 14 10h5.83a2 2 0 0 1 1.92 2.56l-2.33 8A2 2 0 0 1 17.5 22H4a2 2 0 0 1-2-2v-8a2 2 0 0 1 2-2h2.76a2 2 0 0 0 1.79-1.11L12 2h0a3.13 3.13 0 0 1 3 3.88Z"/></svg>
      </button>
      <button type="button" class="fb-btn dislike-btn" aria-label="Dislike">
        <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M17 14V2"/><path d="M9 18.12 10 14H4.17a2 2 0 0 1-1.92-2.56l2.33-8A2 2 0 0 1 6.5 2H20a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-2.76a2 2 0 0 0-1.79 1.11L12 22h0a3.13 3.13 0 0 1-3-3.88Z"/></svg>
      </button>
    </div>
  ` : "";

  card.innerHTML = `
    <img src="${m.poster_url || ""}" alt="${m.title}" loading="lazy" />
    <div class="poster-scrim">
      <div class="card-top">
        <span class="c-emblem"><img src="/static/logo-mark.svg" alt="" /></span>
        ${badgeHtml}
      </div>
      <div class="card-bottom">
        <div class="card-kicker"><span class="k-red">C</span> ${isRec ? t("kicker_rec") : (m.media_type === "tv" ? t("kicker_tv") : t("kicker_movie"))}</div>
        <div class="card-title">${m.title}</div>
        <div class="card-meta">
          ${rating ? `<span class="card-rating">${rating}</span>` : ""}
          ${year ? `<span>${year}</span>` : ""}
        </div>
        ${m.reason ? `<div class="card-reason" title="${m.reason}">${m.reason}</div>` : ""}
        ${marks.length ? `<div class="card-marks">${marks.join("")}</div>` : ""}
        ${fbHtml}
      </div>
    </div>
  `;

  card.onclick = () => navigateToMovie(m.tmdb_id);
  if (isRec) {
    const lBtn = card.querySelector(".like-btn");
    const dBtn = card.querySelector(".dislike-btn");
    lBtn.onclick = (e) => { e.stopPropagation(); sendFeedback(m.tmdb_id, "like", m.position, lBtn); };
    dBtn.onclick = (e) => { e.stopPropagation(); sendFeedback(m.tmdb_id, "dislike", m.position, dBtn); };
  }
  return card;
}

export async function loadGenrePickers() {
  const res = await fetch(`/genres?lang=${state.lang}`);
  const data = await res.json();
  ["fyGenreChips", "settingsGenreChips"].forEach(containerId => {
    const wrap = document.getElementById(containerId);
    if (!wrap) return;
    wrap.innerHTML = "";
    data.items.forEach(g => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "chip" + (state.fySelectedGenres.has(g.genre_id) ? " active" : "");
      btn.textContent = g.genre_name;
      btn.onclick = async () => {
        if (state.fySelectedGenres.has(g.genre_id)) state.fySelectedGenres.delete(g.genre_id);
        else state.fySelectedGenres.add(g.genre_id);
        await savePreferences();
        loadGenrePickers();
        if (state.activeView === "for-you" && state.onForYouRefresh) state.onForYouRefresh();
      };
      wrap.appendChild(btn);
    });
  });
}
