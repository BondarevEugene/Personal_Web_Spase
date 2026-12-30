(() => {
  const button = document.querySelector(".ops-density-toggle");
  if (!button) return;
  const key = "omni-operator-density";
  let mode = "compact";
  try { if (localStorage.getItem(key) === "comfortable") mode = "comfortable"; } catch (_) {}
  function render() {
    document.body.dataset.density = mode;
    button.setAttribute("aria-pressed", String(mode === "comfortable"));
    button.textContent = mode === "comfortable" ? "↕ Просторно" : "↕ Компактно";
    button.title = "Переключить плотность интерфейса";
  }
  button.addEventListener("click", () => {
    mode = mode === "compact" ? "comfortable" : "compact";
    try { localStorage.setItem(key, mode); } catch (_) {}
    render();
  });
  render();
})();
