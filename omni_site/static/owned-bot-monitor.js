"use strict";
(() => {
  const panel = document.getElementById("own-bot-monitor");
  if (!panel || !window.fetch) return;
  const button = panel.querySelector("[data-monitor-refresh]");
  const error = panel.querySelector("[data-monitor-error]");
  const counts = panel.querySelector("[data-monitor-counts]");
  const empty = panel.querySelector("[data-monitor-empty]");
  const fields = Object.fromEntries(
    Array.from(panel.querySelectorAll("[data-monitor-field]"), node => [node.dataset.monitorField, node])
  );
  let busy = false;

  async function refresh() {
    if (busy || document.hidden) return;
    busy = true;
    button.disabled = true;
    const controller = new AbortController();
    const timeout = window.setTimeout(() => controller.abort(), 8000);
    try {
      const response = await fetch("/admin/fleet/monitoring-snapshot", {
        cache: "no-store", credentials: "same-origin", redirect: "error", signal: controller.signal
      });
      if (!response.ok) throw new Error("Snapshot unavailable");
      const { food, numerologics } = await response.json();
      fields["food-status"].textContent = food.status;
      fields["food-status"].dataset.state = food.state;
      fields["food-last"].textContent = food.last_seen || "—";
      fields["numerologics-status"].textContent = numerologics.status;
      fields["numerologics-status"].dataset.state = numerologics.state;
      fields["numerologics-last"].textContent = numerologics.last_seen || "—";
      counts.hidden = !Number.isInteger(numerologics.pdf_delivered);
      empty.hidden = !counts.hidden;
      fields.delivered.textContent = numerologics.pdf_delivered ?? "";
      fields.failed.textContent = numerologics.pdf_failed ?? "";
      error.hidden = true;
    } catch {
      error.hidden = false;
    } finally {
      window.clearTimeout(timeout);
      button.disabled = false;
      busy = false;
    }
  }

  button.hidden = false;
  button.addEventListener("click", refresh);
  document.addEventListener("visibilitychange", refresh);
  window.setInterval(refresh, 30000);
})();
