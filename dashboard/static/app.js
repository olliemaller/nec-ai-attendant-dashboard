// nec-ai-attendant-dashboard: small progressive enhancements. Every page works without JS.
(function () {
  "use strict";

  const csrf = document.body.dataset.csrf || "";

  // Toasts, shared with live.js.
  window.nadToast = function (text, href) {
    const box = document.getElementById("toasts");
    if (!box) return;
    const el = document.createElement("div");
    el.className = "toast";
    if (href) {
      const a = document.createElement("a");
      a.href = href;
      a.textContent = text;
      el.appendChild(a);
    } else {
      el.textContent = text;
    }
    box.appendChild(el);
    setTimeout(() => el.remove(), 6000);
  };

  // Confirm destructive forms.
  document.querySelectorAll("form[data-confirm]").forEach((form) => {
    form.addEventListener("submit", (event) => {
      if (!window.confirm(form.dataset.confirm)) event.preventDefault();
    });
  });

  // Theme toggle without a page reload (the server-side form still works without JS).
  const toggle = document.querySelector("[data-theme-toggle]");
  if (toggle) {
    const order = { auto: "light", light: "dark", dark: "auto" };
    const icons = { auto: "contrast", light: "sun", dark: "moon" };
    toggle.addEventListener("click", async (event) => {
      event.preventDefault();
      const next = toggle.value;
      const body = new URLSearchParams({ csrf_token: csrf, theme: next });
      try {
        await fetch("/theme", { method: "POST", body, credentials: "same-origin", redirect: "manual" });
      } catch (_) { /* the cookie is a nicety; ignore failures */ }
      if (next === "auto") document.documentElement.removeAttribute("data-theme");
      else document.documentElement.dataset.theme = next;
      toggle.dataset.current = next;
      toggle.value = order[next];
      toggle.setAttribute("aria-label", `Colour theme: ${next}. Switch to ${order[next]}`);
      toggle.querySelector("use").setAttribute("href", `/static/icons.svg#${icons[next]}`);
    });
  }

  // Engine status pill in the header.
  const pill = document.getElementById("engine-pill");
  if (pill) {
    const text = pill.querySelector(".pill__text");
    const refresh = async () => {
      try {
        const resp = await fetch("/api/status", { credentials: "same-origin", headers: { "X-Requested-With": "fetch" } });
        if (resp.status === 401) { window.location.href = "/login?ok=expired"; return; }
        const data = await resp.json();
        if (!data.ok) throw new Error("down");
        if (data.active_calls > 0) {
          pill.className = "pill pill--live";
          text.textContent = data.active_calls === 1 ? "On a call" : `${data.active_calls} calls`;
        } else {
          pill.className = "pill pill--ok";
          text.textContent = data.answering_outside ? "Answering" : "Not answering outside";
        }
      } catch (_) {
        pill.className = "pill pill--down";
        text.textContent = "Engine offline";
      }
    };
    refresh();
    setInterval(() => { if (!document.hidden) refresh(); }, 15000);
    document.addEventListener("refresh-status", refresh);
  }
})();
