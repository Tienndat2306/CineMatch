import { I18N } from "../i18n.js";
import { createPosterCard, state, t, toggleFavoritePerson, toggleLibraryStatus } from "../state.js";
import { filterExploreByGenre } from "./explore.js";

export function updateDetailActionButtons(tmdbId) {
  const favBtn = document.getElementById("btnDetailFav");
  const savBtn = document.getElementById("btnDetailSaved");
  const watBtn = document.getElementById("btnDetailWatched");
  if (!favBtn) return;
  favBtn.classList.toggle("active-fav", state.libraryState.favorite.has(tmdbId));
  savBtn.classList.toggle("active-saved", state.libraryState.watchlist.has(tmdbId));
  watBtn.classList.toggle("active-watched", state.libraryState.watched.has(tmdbId));
}

function formatDisplayDate(isoDate) {
  if (!isoDate || isoDate.length < 10) return isoDate || "";
  const [y, m, d] = isoDate.slice(0, 10).split("-");
  return state.lang === "vi" ? `${d}/${m}/${y}` : `${y}-${m}-${d}`;
}

function renderReleaseScheduleHtml(m) {
  const sched = m.release_schedule;
  if (!sched) return "";
  const todayIso = new Date().toISOString().slice(0, 10);
  const isUpcoming = m.showing_status === "upcoming" || (m.release_date && m.release_date >= todayIso);
  if (!isUpcoming) return "";

  const regional = sched.regional_releases || [];
  let userTz = "";
  try { userTz = Intl.DateTimeFormat().resolvedOptions().timeZone || ""; } catch {}

  if (regional.length) {
    const matched = regional.find(r => r.timezone === userTz) || regional.find(r => r.is_vietnam) || regional[0];
    const localRowHtml = matched ? `
      <div class="release-tz-local">
        <span>${t("detail_tz_your_time")} — <strong>${matched.label}</strong> (${matched.offset})</span>
        <strong>${formatDisplayDate(matched.date)}</strong>
      </div>
    ` : "";

    const cardsHtml = regional.map(r => {
      const shiftBadge = r.day_diff !== 0
        ? `<span class="tz-day-shift">${I18N[state.lang].detail_tz_day_diff(r.day_diff)}</span>`
        : "";
      const isHighlight = matched && r.country === matched.country;
      return `
        <div class="release-tz-card ${isHighlight ? "is-origin" : ""}">
          <div class="tz-region">
            <span>${r.label} (${r.country})</span>
            <span class="tz-offset">${r.offset}</span>
          </div>
          <div class="tz-datetime">
            <span>${formatDisplayDate(r.date)}</span>
            ${shiftBadge}
          </div>
          <span class="tz-offset">${r.timezone}</span>
        </div>
      `;
    }).join("");

    return `
      <div class="release-tz-box">
        <div class="release-tz-head">
          <span class="release-tz-title">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/></svg>
            ${t("detail_tz_title")}
          </span>
          <span class="release-tz-origin-note">${t("detail_tz_origin_prefix")}: ${formatDisplayDate(sched.original_date)}</span>
        </div>
        ${localRowHtml}
        <div class="release-tz-grid">${cardsHtml}</div>
      </div>
    `;
  }

  if (!sched.zones || !sched.zones.length) return "";
  let localRowHtml = "";
  try {
    if (userTz && sched.release_at_utc) {
      const dt = new Date(sched.release_at_utc);
      const localStr = new Intl.DateTimeFormat(state.lang === "vi" ? "vi-VN" : "en-US", {
        timeZone: userTz,
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
        hour12: false,
      }).format(dt);
      localRowHtml = `
        <div class="release-tz-local">
          <span>${t("detail_tz_your_time")} (<strong>${userTz}</strong>)</span>
          <strong>${localStr}</strong>
        </div>
      `;
    }
  } catch {}

  const cardsHtml = sched.zones.map(z => {
    const shiftBadge = z.day_diff !== 0
      ? `<span class="tz-day-shift">${I18N[state.lang].detail_tz_day_diff(z.day_diff)}</span>`
      : "";
    return `
      <div class="release-tz-card ${z.is_origin ? "is-origin" : ""}">
        <div class="tz-region">
          <span>${z.label}</span>
          ${z.is_origin ? `<span class="tz-badge-origin">${t("detail_tz_origin_badge")}</span>` : `<span class="tz-offset">${z.offset}</span>`}
        </div>
        <div class="tz-datetime">
          <span>${formatDisplayDate(z.date)}</span>
          <span class="tz-time">${z.time}</span>
          ${shiftBadge}
        </div>
        ${z.is_origin ? `<span class="tz-offset">${z.offset} · ${z.timezone}</span>` : ""}
      </div>
    `;
  }).join("");

  return `
    <div class="release-tz-box">
      <div class="release-tz-head">
        <span class="release-tz-title">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/></svg>
          ${t("detail_tz_title")}
        </span>
        <span class="release-tz-origin-note">${t("detail_tz_origin_prefix")}: ${formatDisplayDate(sched.original_date)} · ${sched.origin_label} (${sched.origin_offset})</span>
      </div>
      ${localRowHtml}
      <div class="release-tz-grid">${cardsHtml}</div>
    </div>
  `;
}

export function openTrailerModal(title, trailers) {
  const list = Array.isArray(trailers) ? trailers.filter(item => item && item.key) : [];
  if (!list.length) return;

  const titleEl = document.getElementById("trailerTitle");
  const frameEl = document.getElementById("trailerFrame");
  const langBar = document.getElementById("trailerLangBar");

  const selectTrailer = (item) => {
    titleEl.textContent = item.label ? `${title} — Trailer (${item.label})` : `${title} — Trailer`;
    frameEl.src = `https://www.youtube.com/embed/${item.key}?autoplay=1`;
    if (langBar) {
      langBar.querySelectorAll(".trailer-lang-btn").forEach(btn => {
        btn.classList.toggle("active", btn.dataset.key === item.key);
      });
    }
  };

  if (langBar) {
    langBar.innerHTML = "";
    if (list.length > 1) {
      langBar.style.display = "flex";
      const lbl = document.createElement("span");
      lbl.className = "trailer-lang-label";
      lbl.textContent = t("trailer_lang_label");
      langBar.appendChild(lbl);

      list.forEach(item => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "chip trailer-lang-btn";
        btn.dataset.key = item.key;
        btn.textContent = item.label || item.lang?.toUpperCase() || "Trailer";
        btn.title = item.name || item.label || "Trailer";
        btn.onclick = () => selectTrailer(item);
        langBar.appendChild(btn);
      });
    } else {
      langBar.style.display = "none";
    }
  }

  selectTrailer(list[0]);
  document.getElementById("trailerModal").classList.add("open");
}

export function closeTrailerModal() {
  document.getElementById("trailerModal").classList.remove("open");
  document.getElementById("trailerFrame").src = "";
  const langBar = document.getElementById("trailerLangBar");
  if (langBar) {
    langBar.style.display = "none";
    langBar.innerHTML = "";
  }
}

export async function loadMovieDetail(tmdbId) {
  state.currentMovieId = tmdbId;
  const container = document.getElementById("detailContent");
  container.innerHTML = `<div class="section-meta" style="padding:20px 0;">Loading...</div>`;

  const res = await fetch(`/movies/${tmdbId}?lang=${state.lang}`);
  if (!res.ok) {
    container.innerHTML = `<div class="empty-box"><h3>Movie not found</h3></div>`;
    return;
  }
  const m = await res.json();
  const statusBadge = m.showing_status === "now_playing"
    ? `<span class="status-pill now_playing">${t("badge_now_playing")}</span>`
    : m.showing_status === "upcoming"
      ? `<span class="status-pill upcoming">${t("badge_upcoming")}</span>`
      : "";

  const genresHtml = (m.genres || []).map(g => `<button type="button" class="chip detail-genre-btn" data-genre-id="${g.genre_id}">${g.genre_name}</button>`).join("");
  const watchHtml = (m.watch_links || []).map(w => `
    <a class="watch-link" href="${w.url}" target="_blank" rel="noopener">
      <span>${w.name}</span>
      <span class="watch-tag">${w.tag}</span>
    </a>
  `).join("");

  const trailers = (m.trailers && m.trailers.length)
    ? m.trailers
    : (m.trailer_key ? [{ key: m.trailer_key, lang: "", label: "" }] : []);

  container.innerHTML = `
    <div class="detail-hero">
      <div class="detail-backdrop" style="background-image:url('${m.poster_url || ""}')"></div>
      <div class="detail-inner">
        <img class="detail-poster" src="${m.poster_url || ""}" alt="${m.title}" />
        <div class="detail-info">
          <h1>${m.title}</h1>
          ${m.original_title && m.original_title !== m.title ? `<div class="detail-orig">${m.original_title}</div>` : ""}
          ${m.tagline ? `<div class="detail-tagline">“${m.tagline}”</div>` : ""}

          <div class="detail-meta-row">
            ${m.media_type === "tv" ? `<span class="status-pill now_playing">${t("kicker_tv")}</span>` : statusBadge}
            ${m.release_date ? `<span>${m.release_date}</span>` : ""}
            ${m.media_type === "tv" && m.number_of_seasons ? `<span>· ${m.number_of_seasons} ${t("detail_seasons")}${m.number_of_episodes ? ` · ${m.number_of_episodes} ${t("detail_episodes")}` : ""}</span>` : ""}
            ${m.runtime_min ? `<span>· ${m.runtime_min} ${t("detail_min")}</span>` : ""}
          </div>

          ${renderReleaseScheduleHtml(m)}

          <div class="score-cards">
            <div class="score-box">
              <div>
                <div class="score-label">IMDb</div>
                <div class="score-val imdb">${m.imdb_rating ? m.imdb_rating.toFixed(1) + "/10" : "N/A"}</div>
                ${m.imdb_votes ? `<div class="score-votes">${m.imdb_votes.toLocaleString()} ${t("detail_votes")}</div>` : ""}
              </div>
            </div>
            <div class="score-box">
              <div>
                <div class="score-label">TMDB</div>
                <div class="score-val tmdb">${m.vote_average ? m.vote_average.toFixed(1) + "/10" : "N/A"}</div>
                ${m.vote_count ? `<div class="score-votes">${m.vote_count.toLocaleString()} ${t("detail_votes")}</div>` : ""}
              </div>
            </div>
          </div>

          <div class="detail-actions">
            ${trailers.length ? `
              <button type="button" class="act-btn primary" id="btnOpenTrailer">
                <svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor"><polygon points="5 3 19 12 5 21 5 3"/></svg>
                ${t("detail_watch_trailer")}
              </button>
            ` : ""}
            <button type="button" class="act-btn" id="btnDetailFav">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M19 14c1.49-1.46 3-3.21 3-5.5A5.5 5.5 0 0 0 16.5 3c-1.76 0-3 .5-4.5 2-1.5-1.5-2.74-2-4.5-2A5.5 5.5 0 0 0 2 8.5c0 2.3 1.5 4.05 3 5.5l7 7Z"/></svg>
              ${t("detail_fav")}
            </button>
            <button type="button" class="act-btn" id="btnDetailSaved">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="m19 21-7-4-7 4V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2v16z"/></svg>
              ${t("detail_saved")}
            </button>
            <button type="button" class="act-btn" id="btnDetailWatched">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M20 6 9 17l-5-5"/></svg>
              ${t("detail_watched")}
            </button>
          </div>

          <div class="chips" style="margin-bottom:16px;">${genresHtml}</div>

          <div class="detail-overview">${m.overview || t("detail_no_overview")}</div>

          <div class="credits-grid">
            <div>
              <div class="credits-label">${m.media_type === "tv" ? t("detail_creator") : t("detail_director")} <span style="text-transform:none;opacity:0.75;">${t("detail_click_person")}</span></div>
              <div class="chips" style="margin-bottom:0;" id="detailDirectors"></div>
            </div>
            <div>
              <div class="credits-label">${t("detail_cast")} <span style="text-transform:none;opacity:0.75;">${t("detail_click_person")}</span></div>
              <div class="chips" style="margin-bottom:0;" id="detailCast"></div>
            </div>
          </div>

          <div class="watch-section">
            <h3>${t("detail_where_watch")}</h3>
            <div class="watch-links">${watchHtml}</div>
          </div>
        </div>
      </div>
    </div>

    <div class="section-block">
      <div class="section-header">
        <h2 class="section-title">${t("detail_similar")}</h2>
      </div>
      <div id="detailSimilarRail" class="poster-rail"></div>
    </div>
  `;

  updateDetailActionButtons(m.tmdb_id);
  container.querySelectorAll(".detail-genre-btn").forEach(btn => {
    btn.onclick = () => filterExploreByGenre(Number(btn.getAttribute("data-genre-id")));
  });
  document.getElementById("btnDetailFav").onclick = () => toggleLibraryStatus(m.tmdb_id, "favorite");
  document.getElementById("btnDetailSaved").onclick = () => toggleLibraryStatus(m.tmdb_id, "watchlist");
  document.getElementById("btnDetailWatched").onclick = () => toggleLibraryStatus(m.tmdb_id, "watched");

  const trailerBtn = document.getElementById("btnOpenTrailer");
  if (trailerBtn && trailers.length) {
    trailerBtn.onclick = () => openTrailerModal(m.title, trailers);
  }

  const renderPersonChips = (elId, list) => {
    const el = document.getElementById(elId);
    if (!el) return;
    if (!list || !list.length) { el.textContent = "—"; return; }
    list.forEach(p => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "chip" + (state.fySelectedPeople.has(Number(p.person_id)) ? " active" : "");
      b.setAttribute("data-person-id", String(p.person_id));
      b.textContent = p.person_name;
      b.onclick = () => toggleFavoritePerson(p);
      el.appendChild(b);
    });
  };
  renderPersonChips("detailDirectors", m.director_items);
  renderPersonChips("detailCast", m.cast_items);

  const simRail = document.getElementById("detailSimilarRail");
  (m.similar_movies || []).forEach(sm => simRail.appendChild(createPosterCard(sm, false)));
}

export function initDetail() {
  state.onDetailButtonsSync = updateDetailActionButtons;

  document.getElementById("detailBackBtn").onclick = () => { location.hash = "#" + state.previousView; };
  document.getElementById("closeTrailerBtn").onclick = closeTrailerModal;
  document.getElementById("trailerModal").onclick = (e) => {
    if (e.target.id === "trailerModal") closeTrailerModal();
  };
}
