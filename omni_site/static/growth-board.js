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
  const picker = document.querySelector('[data-lane-picker]');
  const laneSelect = picker?.querySelector('[data-lane-select]');
  const lanes = Array.from(board.querySelectorAll('[data-lane]'));
  if (laneSelect && lanes.length && window.matchMedia) {
    const switches = Array.from(picker.querySelectorAll('[data-stage-switch]'));
    const narrow = window.matchMedia('(max-width: 640px)');
    const summary = document.querySelector('[data-board-summary]');
    const fitSummary = () => { if (summary) summary.open = !narrow.matches; };
    const breakpoint = () => {
      const mobile = narrow.matches;
      const work = board.closest('.queue-work');
      const visible = lanes.find(lane => lane.dataset.lane === laneSelect.value) || lanes[0];
      picker.hidden = !mobile;
      work?.classList.toggle('has-mobile-lane', mobile);
      board.querySelectorAll('input[name="mobile_board"]').forEach(field => {
        field.value = mobile ? 'true' : 'false';
      });
      for (const lane of lanes) lane.hidden = mobile && lane !== visible;
      for (const button of switches) {
        button.setAttribute('aria-pressed', String(button.dataset.stageSwitch === visible.dataset.lane));
      }
    };
    const syncFromLocation = () => {
      const target = document.getElementById(location.hash.slice(1));
      const chosen = target?.closest('[data-lane]');
      const lane = lanes.includes(chosen)
        ? chosen
        : (lanes.find(item => item.querySelector('[data-lead]')) || lanes[0]);
      laneSelect.value = lane.dataset.lane;
      breakpoint();
    };
    laneSelect.addEventListener('change', () => {
      const chosen = lanes.find(lane => lane.dataset.lane === laneSelect.value);
      if (!chosen) return;
      breakpoint();
      // Preserve the visible stage on reload/back without jumping past the picker.
      try { history.replaceState(history.state, '', '#' + chosen.id); } catch {
        // The picker still works in webviews with a restricted history API.
      }
    });
    for (const button of switches) {
      button.addEventListener('click', () => {
        laneSelect.value = button.dataset.stageSwitch;
        laneSelect.dispatchEvent(new Event('change'));
      });
    }
    narrow.addEventListener('change', breakpoint);
    narrow.addEventListener('change', fitSummary);
    fitSummary();
    window.addEventListener('hashchange', syncFromLocation);
    syncFromLocation();
  }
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
