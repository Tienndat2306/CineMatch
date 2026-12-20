import { createPosterCard, state } from "../state.js";

export function renderLibrary() {
  const items = state.libraryState.data[state.activeLibTab] || [];
  const grid = document.getElementById("libGrid");
  const empty = document.getElementById("libEmpty");
  grid.innerHTML = "";
  empty.style.display = items.length ? "none" : "block";
  items.forEach(m => grid.appendChild(createPosterCard(m, false)));
}

export function initLibrary() {
  document.querySelectorAll("[data-libtab]").forEach(btn => {
    btn.onclick = () => {
      state.activeLibTab = btn.getAttribute("data-libtab");
      document.querySelectorAll("[data-libtab]").forEach(b => b.classList.toggle("active", b === btn));
      renderLibrary();
    };
  });
}
