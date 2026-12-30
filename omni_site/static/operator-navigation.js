(() => {
  const button = document.querySelector(".ops-nav-toggle");
  const nav = document.getElementById("ops-nav");
  if (!button || !nav) return;
  const desktop = matchMedia("(min-width: 960px)");
  const show = (open) => {
    nav.hidden = !open;
    button.setAttribute("aria-expanded", String(open));
    button.querySelector("span").textContent = open ? "Закрыть" : "Меню";
  };
  const resize = () => {
    button.hidden = desktop.matches;
    show(desktop.matches);
  };
  button.addEventListener("click", () => show(nav.hidden));
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !desktop.matches && !nav.hidden) {
      show(false);
      button.focus();
    }
  });
  nav.addEventListener("click", (event) => {
    if (!desktop.matches && event.target.closest("a")) show(false);
  });
  desktop.addEventListener("change", resize);
  resize();
})();
