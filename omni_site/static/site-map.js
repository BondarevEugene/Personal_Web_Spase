(() => {
  const search = document.querySelector('[data-map-search]');
  const input = document.getElementById('route-map-query');
  if (!search || !input) return;
  const status = search.querySelector('[data-map-results]');
  const shortcuts = document.querySelector('[data-map-shortcuts]');
  const groups = [...document.querySelectorAll('[data-map-branch]')];
  const normal = text => text.toLocaleLowerCase('ru').replace(/ё/g, 'е').trim();
  let previous = null;
  search.hidden = false;
  function apply() {
    const words = normal(input.value).split(/\s+/).filter(Boolean);
    const active = words.length > 0;
    if (active && !previous) previous = new Map(groups.map(group => [group, group.open]));
    let matches = 0;
    for (const group of groups) {
      const heading = normal(group.querySelector('summary').textContent);
      const items = [...group.querySelectorAll('[data-map-link]')];
      let count = 0;
      for (const item of items) {
        const link = item.querySelector('a');
        const corpus = normal(heading + ' ' + link.textContent + ' ' + link.getAttribute('href'));
        const visible = words.every(word => corpus.includes(word));
        item.hidden = !visible;
        if (visible) count++;
      }
      matches += count;
      group.hidden = active && count === 0;
      if (active) group.open = count > 0;
      else if (previous) group.open = previous.get(group);
    }
    shortcuts.hidden = active;
    status.hidden = !active;
    status.textContent = active ? (matches ? 'Найдено: ' + matches : 'Ничего не найдено. Попробуйте другое название.') : '';
    if (!active) previous = null;
  }
  input.addEventListener('input', apply);
})();
