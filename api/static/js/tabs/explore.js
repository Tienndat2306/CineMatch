import { I18N } from "../i18n.js";
import { createPosterCard, state } from "../state.js";

let expMediaType = "all";
let expGenres = new Set();
let expPerson = null;

export async function loadExploreGenres() {
  const res = await fetch(`/genres?lang=${state.lang}`);
  const data = await res.json();
  const wrap = document.getElementById("expGenreChips");
  wrap.innerHTML = "";
  data.items.forEach(g => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "chip" + (expGenres.has(g.genre_id) ? " active" : "");
    btn.textContent = g.genre_name;
    btn.onclick = () => {
      if (expGenres.has(g.genre_id)) expGenres.delete(g.genre_id);
      else expGenres.add(g.genre_id);
      btn.classList.toggle("active");
      loadExplore();
    };
    wrap.appendChild(btn);
  });
}

export function renderExpPersonPill() {
  const wrap = document.getElementById("expPersonPill");
  if (!wrap) return;
  wrap.innerHTML = "";
  if (!expPerson) return;
  const b = document.createElement("button");
  b.type = "button";
  b.className = "chip active";
  b.textContent = `${expPerson.person_name} ×`;
  b.onclick = () => { expPerson = null; renderExpPersonPill(); loadExplore(); };
  wrap.appendChild(b);
}

export async function loadExplore() {
  const q = document.getElementById("expTitleInput").value.trim();
  const sort = document.getElementById("expSortSelect").value;
  const gParam = Array.from(expGenres).join(",");
  const pParam = expPerson ? `&person_id=${expPerson.person_id}` : "";
  const res = await fetch(`/movies/explore?q=${encodeURIComponent(q)}&media_type=${expMediaType}&genres=${gParam}${pParam}&sort=${sort}&lang=${state.lang}&limit=25`);
  const data = await res.json();

  document.getElementById("exploreCount").textContent = I18N[state.lang].exp_count(data.items.length, data.total);
  const grid = document.getElementById("expGrid");
  const empty = document.getElementById("expEmpty");
  grid.innerHTML = "";
  empty.style.display = data.items.length ? "none" : "block";
  data.items.forEach(m => grid.appendChild(createPosterCard(m, false)));
}

export function filterExploreByGenre(gid) {
  expGenres = new Set([gid]);
  expPerson = null;
  expMediaType = "all";
  document.getElementById("expTitleInput").value = "";
  document.querySelectorAll("#expMediaFilter .seg-btn").forEach(b => b.classList.toggle("active", b.dataset.mt === "all"));
  renderExpPersonPill();
  location.hash = "#explore";
}

export function initExplore() {
  document.querySelectorAll("#expMediaFilter .seg-btn").forEach(btn => {
    btn.onclick = () => {
      expMediaType = btn.dataset.mt;
      document.querySelectorAll("#expMediaFilter .seg-btn").forEach(b => b.classList.toggle("active", b === btn));
      loadExplore();
    };
  });
  document.getElementById("expSortSelect").onchange = () => loadExplore();

  let expTitleTimer = null;
  document.getElementById("expTitleInput").addEventListener("input", () => {
    clearTimeout(expTitleTimer);
    expTitleTimer = setTimeout(() => loadExplore(), 200);
  });

  document.getElementById("expClearBtn").onclick = () => {
    expGenres.clear();
    expPerson = null;
    expMediaType = "all";
    document.getElementById("expTitleInput").value = "";
    document.getElementById("expPersonInput").value = "";
    document.getElementById("expSortSelect").value = "rating";
    document.querySelectorAll("#expMediaFilter .seg-btn").forEach(b => b.classList.toggle("active", b.dataset.mt === "all"));
    renderExpPersonPill();
    loadExploreGenres();
    loadExplore();
  };

  const expPersonInput = document.getElementById("expPersonInput");
  const expPersonDropdown = document.getElementById("expPersonDropdown");
  let expPersonTimer = null;
  async function doExpPersonSearch(q) {
    const res = await fetch(`/people/search?q=${encodeURIComponent(q)}&limit=10`);
    const data = await res.json();
    expPersonDropdown.innerHTML = "";
    if (!data.items.length) { expPersonDropdown.style.display = "none"; return; }
    data.items.forEach(p => {
      const div = document.createElement("div");
      div.className = "dropdown-item";
      div.innerHTML = `<div style="flex:1;"><div style="font-weight:600;font-size:0.86rem;color:#fff">${p.person_name}</div><div style="font-size:0.75rem;color:#9ca3af">${p.role} · ${p.title_count} titles</div></div>`;
      div.onclick = () => {
        expPerson = p;
        expPersonInput.value = "";
        expPersonDropdown.style.display = "none";
        renderExpPersonPill();
        loadExplore();
      };
      expPersonDropdown.appendChild(div);
    });
    expPersonDropdown.style.display = "block";
  }
  expPersonInput.addEventListener("focus", () => doExpPersonSearch(expPersonInput.value));
  expPersonInput.addEventListener("input", () => {
    clearTimeout(expPersonTimer);
    expPersonTimer = setTimeout(() => doExpPersonSearch(expPersonInput.value), 180);
  });
}
