const navigation = document.querySelector(".discovery-admin-nav");
if (navigation && matchMedia("(max-width: 62rem)").matches) navigation.open = false;

for (const region of document.querySelectorAll(".results")) {
  if (!region.hasAttribute("tabindex")) region.tabIndex = 0;
  region.setAttribute("role", "region");
  region.setAttribute("aria-label", "Resultados da listagem");
}
