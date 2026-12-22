/* OMNIFACTORY public business-impact calculator. No tracking, no external APIs. */
(function () {
  "use strict";
  const form = document.getElementById("growth-calculator");
  if (!form) return;
  const number = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 1 });
  const money = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 0 });
  function numeric(id, min, max) {
    const element = document.getElementById(id);
    const value = Number(element.value);
    return Number.isFinite(value) ? Math.min(max, Math.max(min, value)) : 0;
  }
  function recalculate() {
    const count = numeric("growth-volume", 1, 1000000);
    const minutes = numeric("growth-minutes", 1, 480);
    const rate = numeric("growth-rate", 0, 100000);
    const share = numeric("growth-share", 0, 100);
    const hours = count * minutes * share / 6000;
    const estimate = hours * rate;
    document.getElementById("growth-share-value").textContent = number.format(share) + "%";
    document.getElementById("growth-hours").textContent = number.format(hours);
    document.getElementById("growth-money").textContent = money.format(estimate);
    document.getElementById("growth-method").textContent =
      number.format(count) + " операций × " + number.format(minutes) +
      " минут × " + number.format(share) + "% = " + number.format(hours) + " часа(ов).";
  }
  // Hypothetical starting inputs: these are NOT measured project outcomes.
  const presets = Object.freeze({
    food: { count: 120, minutes: 12, rate: 250, share: 50 },
    crm: { count: 450, minutes: 6, rate: 300, share: 65 },
    bot: { count: 300, minutes: 5, rate: 240, share: 70 }
  });
  document.querySelectorAll("[data-growth-preset]").forEach(function(button) {
    button.addEventListener("click", function () {
      const preset = presets[button.dataset.growthPreset];
      if (!preset) return;
      document.getElementById("growth-volume").value = String(preset.count);
      document.getElementById("growth-minutes").value = String(preset.minutes);
      document.getElementById("growth-rate").value = String(preset.rate);
      document.getElementById("growth-share").value = String(preset.share);
      document.querySelectorAll("[data-growth-preset]").forEach(function(item) {
        item.setAttribute("aria-pressed", String(item === button));
      });
      recalculate();
    });
  });
  form.addEventListener("input", function (event) {
    // Any manual change makes the values the visitor's own scenario.
    if (event.isTrusted) document.querySelectorAll("[data-growth-preset]").forEach(function(item) {
      item.setAttribute("aria-pressed", "false");
    });
  });
  form.addEventListener("input", recalculate);
  form.addEventListener("submit", function(event){event.preventDefault();recalculate();});
  recalculate();
  // Qualifier is a native GET form. Only bounded campaign codes may follow it;
  // free-text problem and contact are never included in its URL.
  const qualifier = document.getElementById("growth-solution");
  if (qualifier) {
    const params = new URLSearchParams(window.location.search);
    ["utm_source", "utm_medium", "utm_campaign"].forEach(function(key) {
      const value = (params.get(key) || "").trim();
      if (!/^[\p{L}\p{N}_.-]{1,80}$/u.test(value)) return;
      const input = document.createElement("input");
      input.type = "hidden";
      input.name = key;
      input.value = value;
      qualifier.append(input);
      // Direct contact links on the showroom retain the same attribution.
      document.querySelectorAll('a[href*="form=1"]').forEach(function(link) {
        const url = new URL(link.href);
        if (url.origin !== window.location.origin || url.pathname !== "/studio") return;
        url.searchParams.set(key, value);
        link.href = url.pathname + url.search + url.hash;
      });
    });
  }
}());
