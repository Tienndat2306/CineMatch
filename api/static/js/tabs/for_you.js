import { createPosterCard, state, toggleFavoritePerson } from "../state.js";

let fyMediaType = "all";

export async function loadForYou() {
  const onlyShowing = document.getElementById("fyOnlyShowing").checked;
  const gParam = Array.from(state.fySelectedGenres).join(",");
  const res = await fetch(`/for-you/${state.sessionId}?only_showing=${onlyShowing}&genres=${gParam}&media_type=${fyMediaType}&limit=15&lang=${state.lang}`);
  const data = await res.json();

  const grid = document.getElementById("fyGrid");
  const empty = document.getElementById("fyEmpty");
  grid.innerHTML = "";

  if (!data.has_signals || !data.items.length) {
    empty.style.display = "block";
    return;
  }
  empty.style.display = "none";
  state.fyLastRequestId = data.request_id;
  data.items.forEach(m => grid.appendChild(createPosterCard(m, true)));
}

export function initForYou() {
  state.onForYouRefresh = loadForYou;

  document.getElementById("fyExploreBtn").onclick = () => { location.hash = "#home"; };
  document.getElementById("fyOnlyShowing").onchange = () => loadForYou();
  document.querySelectorAll("#fyMediaFilter .seg-btn").forEach(btn => {
    btn.onclick = () => {
      fyMediaType = btn.dataset.mt;
      document.querySelectorAll("#fyMediaFilter .seg-btn").forEach(b => b.classList.toggle("active", b === btn));
      loadForYou();
    };
  });

  // People search dropdown (Favorite Actors / Directors)
  const personSearchInput = document.getElementById("personSearchInput");
  const personSearchDropdown = document.getElementById("personSearchDropdown");
  let personTimer = null;
  async function doPersonSearch(q) {
    const res = await fetch(`/people/search?q=${encodeURIComponent(q)}&limit=10`);
    const data = await res.json();
    personSearchDropdown.innerHTML = "";
    if (!data.items.length) { personSearchDropdown.style.display = "none"; return; }
    data.items.forEach(p => {
      const div = document.createElement("div");
      div.className = "dropdown-item";
      const selected = state.fySelectedPeople.has(Number(p.person_id));
      div.innerHTML = `
        <div style="flex:1;">
          <div style="font-weight:600;font-size:0.86rem;color:#fff">${p.person_name} ${selected ? "✓" : ""}</div>
          <div style="font-size:0.75rem;color:#9ca3af">${p.role} · ${p.title_count} titles</div>
        </div>
      `;
      div.onclick = () => {
        toggleFavoritePerson(p);
        personSearchInput.value = "";
        personSearchDropdown.style.display = "none";
      };
      personSearchDropdown.appendChild(div);
    });
    personSearchDropdown.style.display = "block";
  }
  personSearchInput.addEventListener("focus", () => doPersonSearch(personSearchInput.value));
  personSearchInput.addEventListener("input", () => {
    clearTimeout(personTimer);
    personTimer = setTimeout(() => doPersonSearch(personSearchInput.value), 180);
  });
}
