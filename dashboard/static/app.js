// nec-ai-attendant-dashboard: small progressive enhancements. Every page works without JS.
(function () {
  "use strict";

  const csrf = document.body.dataset.csrf || "";

  // Toasts, shared with live.js. Text only; the link (if any) is a same-site path.
  window.nadToast = function (text, href) {
    const box = document.getElementById("toasts");
    if (!box) return;
    const el = document.createElement("div");
    el.className = "toast";
    if (href && href.startsWith("/") && !href.startsWith("//")) {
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

  // New-message badge on the Messages link (and in the tab title).
  const baseTitle = document.title;
  window.nadSetBadge = function (count) {
    const n = Number(count) || 0;
    document.querySelectorAll("[data-badge=messages]").forEach((el) => {
      el.textContent = n > 99 ? "99+" : String(n);
      el.hidden = n === 0;
      const link = el.closest("a");
      if (link) link.setAttribute("aria-label", n ? `Messages, ${n} new` : "Messages");
    });
    document.title = n ? `(${n > 99 ? "99+" : n}) ${baseTitle}` : baseTitle;
  };

  // Confirm destructive forms, and stop a double tap sending the same form twice.
  document.querySelectorAll("form").forEach((form) => {
    form.addEventListener("submit", (event) => {
      if (form.dataset.busy === "1") {
        event.preventDefault();
        return;
      }
      if (form.dataset.confirm && !window.confirm(form.dataset.confirm)) {
        event.preventDefault();
        return;
      }
      if (form.method.toLowerCase() === "post") {
        form.dataset.busy = "1";
        form.setAttribute("aria-busy", "true");
        setTimeout(() => { form.dataset.busy = ""; form.removeAttribute("aria-busy"); }, 8000);
      }
    });
  });
  window.addEventListener("pageshow", () => {
    document.querySelectorAll("form[data-busy]").forEach((f) => { f.dataset.busy = ""; f.removeAttribute("aria-busy"); });
  });

  // Theme toggle without a page reload (the server-side form still works without JS).
  const toggle = document.querySelector("[data-theme-toggle]");
  if (toggle) {
    const order = { auto: "light", light: "dark", dark: "auto" };
    const icons = { auto: "contrast", light: "sun", dark: "moon" };
    const names = { auto: "match the system", light: "light", dark: "dark" };
    toggle.addEventListener("click", async (event) => {
      event.preventDefault();
      const next = toggle.value;
      if (!order[next]) return;
      const body = new URLSearchParams({ csrf_token: csrf, theme: next });
      try {
        await fetch("/theme", { method: "POST", body, credentials: "same-origin", redirect: "manual" });
      } catch (_) { /* the cookie is a nicety; ignore failures */ }
      if (next === "auto") document.documentElement.removeAttribute("data-theme");
      else document.documentElement.dataset.theme = next;
      toggle.dataset.current = next;
      toggle.value = order[next];
      toggle.setAttribute("aria-label", `Colour theme: ${names[next]}. Switch to ${names[order[next]]}`);
      const use = toggle.querySelector("use");
      use.setAttribute("href", use.getAttribute("href").replace(/#.*$/, `#${icons[next]}`));
      document.querySelectorAll('meta[name="theme-color"]').forEach((m) => {
        const dark = next === "dark" || (next === "auto" && m.media.includes("dark"));
        m.content = dark ? "#000000" : "#ffffff";
      });
    });
  }

  // Engine status pill in the header, and the message badge.
  const pill = document.getElementById("engine-pill");
  if (pill) {
    const text = pill.querySelector(".pill__text");
    let busy = false;
    const refresh = async () => {
      if (busy) return;
      busy = true;
      try {
        const resp = await fetch("/api/status", { credentials: "same-origin", headers: { "X-Requested-With": "fetch" } });
        if (resp.status === 401) {
          window.location.href = "/login?ok=expired&next=" + encodeURIComponent(location.pathname + location.search);
          return;
        }
        const data = await resp.json();
        if (!data.ok) throw new Error("down");
        if (data.active_calls > 0) {
          pill.className = "pill pill--live";
          text.textContent = data.active_calls === 1 ? "On a call" : `${data.active_calls} calls`;
        } else if (data.answering_outside) {
          pill.className = "pill pill--ok";
          text.textContent = "Answering";
        } else {
          pill.className = "pill pill--warn";
          text.textContent = "Not answering";
        }
        if (data.new_messages != null) window.nadSetBadge(data.new_messages);
      } catch (_) {
        pill.className = "pill pill--down";
        text.textContent = "Engine offline";
      } finally {
        busy = false;
      }
    };
    refresh();
    setInterval(() => { if (!document.hidden) refresh(); }, 30000);
    document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });
    document.addEventListener("refresh-status", refresh);
  }

  // Calls page: submit the filters as soon as a select changes (the button still works).
  document.querySelectorAll("form[data-autosubmit] select, form[data-autosubmit] input[type=date]").forEach((el) => {
    el.addEventListener("change", () => el.form.requestSubmit ? el.form.requestSubmit() : el.form.submit());
  });

  // Settings: show when there are unsaved changes, and hide the quiet-hours times while quiet hours are off.
  const settingsForm = document.querySelector("[data-settings-form]");
  if (settingsForm) {
    const bar = settingsForm.querySelector("[data-settings-actions]");
    const state = settingsForm.querySelector("[data-settings-state]");
    const snapshot = () => new URLSearchParams(new FormData(settingsForm)).toString();
    const initial = snapshot();
    let dirty = false;
    const refresh = () => {
      dirty = snapshot() !== initial;
      bar.classList.toggle("is-dirty", dirty);
      state.textContent = dirty ? "Unsaved changes" : "All saved";
      settingsForm.querySelectorAll("[data-depends-on]").forEach((el) => {
        const sw = document.getElementById(el.dataset.dependsOn);
        if (sw) el.hidden = !sw.checked;
      });
    };
    settingsForm.addEventListener("input", refresh);
    settingsForm.addEventListener("change", refresh);
    settingsForm.addEventListener("submit", () => { dirty = false; });
    window.addEventListener("beforeunload", (e) => { if (dirty) { e.preventDefault(); e.returnValue = ""; } });
    refresh();
  }
})();
