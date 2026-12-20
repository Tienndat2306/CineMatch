import { createPosterCard, state } from "../state.js";

let homeMediaType = "all";

export async function loadCatalog() {
  const res = await fetch(`/movies/catalog?limit=15&lang=${state.lang}&media_type=${homeMediaType}`);
  const data = await res.json();

  const fill = (id, list) => {
    const el = document.getElementById(id);
    el.innerHTML = "";
    (list || []).forEach(m => el.appendChild(createPosterCard(m, false)));
  };
  fill("homeShowcase", (data.featured && data.featured.length ? data.featured : (data.popular || []).slice(0, 5)));
  fill("homeTvSeries", data.tv_series);
  fill("homeNowPlaying", data.now_playing);
  fill("homeUpcoming", data.upcoming);
  fill("homePopular", data.top_rated || data.popular || []);

  document.getElementById("homeTvBlock").style.display = homeMediaType === "movie" ? "none" : "block";
  document.getElementById("homeNowBlock").style.display = homeMediaType === "tv" ? "none" : "block";
  document.getElementById("homeUpBlock").style.display = homeMediaType === "tv" ? "none" : "block";
}

export function initHome() {
  document.querySelectorAll("#homeMediaFilter .seg-btn").forEach(btn => {
    btn.onclick = () => {
      homeMediaType = btn.dataset.mt;
      document.querySelectorAll("#homeMediaFilter .seg-btn").forEach(b => b.classList.toggle("active", b === btn));
      loadCatalog();
    };
  });
}
