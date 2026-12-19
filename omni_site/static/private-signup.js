"use strict";
(() => {
  const code = location.hash.slice(1);
  if (!/^[A-Za-z0-9_-]{43}$/.test(code)) return;
  const form = document.getElementById("invite-open");
  form.elements.code.value = code;
  form.hidden = false;
  document.getElementById("invite-status").textContent = "Продолжите, чтобы открыть форму выбора пароля.";
  history.replaceState(null, "", location.pathname);
})();
