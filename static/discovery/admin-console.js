const navigation = document.querySelector(".discovery-admin-nav");
if (navigation && matchMedia("(max-width: 62rem)").matches) navigation.open = false;

const filters = document.querySelector(".admin-filters");
if (filters) {
  const stacked = matchMedia("(max-width: 51.25rem)");
  const layoutFilters = () => { filters.open = !stacked.matches; };
  layoutFilters();
  stacked.addEventListener("change", layoutFilters);
}

for (const region of document.querySelectorAll(".results")) {
  if (!region.hasAttribute("tabindex")) region.tabIndex = 0;
  region.setAttribute("role", "region");
  region.setAttribute("aria-label", "Resultados da listagem");
}
