(() => {
  const formatDate = new Intl.DateTimeFormat('ru-RU', {dateStyle: 'short', timeStyle: 'short'});
  document.querySelectorAll('.lead time[datetime$="Z"]').forEach(time => {
    const date = new Date(time.dateTime);
    if (!Number.isNaN(date.valueOf())) time.textContent = formatDate.format(date);
  });
  if (document.querySelector('[data-step-invalid]') && location.hash.startsWith('#lead-')) {
    const editor = document.getElementById(location.hash.slice(1))?.querySelector('.step-editor');
    if (editor) editor.open = true;
  }
  const board = document.querySelector('.board');
  if (!board) return;
  let moving = null;

  function clear() {
    moving?.classList.remove('is-dragging');
    board.querySelectorAll('.is-target').forEach(lane => lane.classList.remove('is-target'));
    moving = null;
  }

  board.addEventListener('dragstart', event => {
    const grip = event.target.closest('[data-grip]');
    if (!grip || !event.dataTransfer) return;
    moving = grip.closest('[data-lead]');
    event.dataTransfer.effectAllowed = 'move';
    // Never put the lead ID, name or contact info on the drag clipboard.
    event.dataTransfer.setData('text/plain', 'Move card');
    moving?.classList.add('is-dragging');
  });
  board.addEventListener('dragover', event => {
    const lane = event.target.closest('[data-lane]');
    if (!moving || !lane || lane.dataset.lane === moving.dataset.stage) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = 'move';
    board.querySelectorAll('.is-target').forEach(other => other.classList.toggle('is-target', other === lane));
    lane.classList.add('is-target');
  });
  board.addEventListener('dragleave', event => {
    const lane = event.target.closest('[data-lane]');
    if (lane && !lane.contains(event.relatedTarget)) lane.classList.remove('is-target');
  });
  board.addEventListener('drop', event => {
    const lane = event.target.closest('[data-lane]');
    if (!moving || !lane || lane.dataset.lane === moving.dataset.stage) return;
    event.preventDefault();
    const form = moving.querySelector('form.move');
    const select = form.elements.namedItem('status');
    select.value = lane.dataset.lane;
    clear();
    if (select.value) form.requestSubmit();
  });
  document.addEventListener('dragend', clear);
})();
