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

  // Page changes: mark the page as leaving so the stylesheet can show a loading bar while the
  // server asks the engine (pages are rendered there, so a slow engine means a slow page).
  const leaving = () => {
    document.documentElement.classList.add("is-leaving");
    setTimeout(() => document.documentElement.classList.remove("is-leaving"), 8000);  // a download, not a page
  };
  document.addEventListener("click", (e) => {
    const a = e.target.closest("a[href]");
    if (!a || e.defaultPrevented || e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    if (a.target || a.hasAttribute("download") || a.origin !== location.origin || a.hash || a.getAttribute("href").startsWith("#")) return;
    leaving();
  });
  document.addEventListener("submit", (e) => { if (!e.defaultPrevented) leaving(); });
  window.addEventListener("pageshow", () => document.documentElement.classList.remove("is-leaving"));

  // Recording waveform: decode the WAV on first play and draw it above the player. The native player
  // stays the accessible control; the bars are a picture of the call you can click to seek. Until they
  // are drawn, or if they can't be, a plain line holds their place and works the same way.
  const player = document.querySelector("audio.player");
  if (player && window.OfflineAudioContext && window.fetch) {
    const NS = "http://www.w3.org/2000/svg";
    const BARS = 80;
    const MAX_BYTES = 10 * 1024 * 1024;  // about 11 minutes of 8 kHz mono; longer calls keep the line
    const wave = document.createElement("div");
    wave.className = "wave";
    wave.setAttribute("aria-hidden", "true");
    player.before(wave);
    const draw = (peaks, cls) => {
      const svg = document.createElementNS(NS, "svg");
      svg.setAttribute("viewBox", `0 0 ${BARS * 4} 48`);
      svg.setAttribute("preserveAspectRatio", "none");
      svg.setAttribute("class", cls);
      peaks.forEach((peak, i) => {
        const h = Math.max(2, peak * 44);
        const r = document.createElementNS(NS, "rect");
        for (const [k, v] of Object.entries({ x: i * 4 + 0.5, y: 24 - h / 2, width: 3, height: h, rx: 1.5 })) r.setAttribute(k, v);
        svg.appendChild(r);
      });
      return svg;
    };
    const get = (headers) => fetch(player.getAttribute("src"), { credentials: "same-origin", headers })
      .then((r) => { if (!r.ok) throw new Error(String(r.status)); return r; });
    const load = async () => {
      wave.classList.add("is-loading");
      try {
        // Ask for one byte: the answer's Content-Range ends with the size of the whole file.
        const probe = await get({ Range: "bytes=0-0" });
        await probe.body.cancel();
        const size = Number((probe.headers.get("content-range") || "").split("/")[1]);
        if (!(size <= MAX_BYTES)) return;
        const buf = await (await get()).arrayBuffer();
        // Decoded at 8 kHz, not the device's 48: a sixth of the memory, and plenty for 80 bars.
        const data = (await new OfflineAudioContext(1, 1, 8000).decodeAudioData(buf)).getChannelData(0);
        const step = Math.max(1, Math.floor(data.length / BARS));
        const peaks = [];
        for (let i = 0; i < BARS; i++) {
          let m = 0;
          for (let j = i * step, end = Math.min(data.length, j + step); j < end; j++) m = Math.max(m, Math.abs(data[j]));
          peaks.push(m);
        }
        const top = Math.max(...peaks) || 1;
        const scaled = peaks.map((v) => v / top);
        wave.append(draw(scaled, "wave__all"), draw(scaled, "wave__played"));
        wave.classList.add("is-ready");
      } catch (_) {
        // No picture; the player works without it.
      } finally {
        wave.classList.remove("is-loading");
      }
    };
    player.addEventListener("play", load, { once: true });
    let frame = 0;
    const sync = () => {
      wave.style.setProperty("--p", player.duration ? String(player.currentTime / player.duration) : "0");
      frame = player.paused ? 0 : requestAnimationFrame(sync);
    };
    player.addEventListener("play", () => { wave.classList.add("is-playing"); if (!frame) sync(); });
    player.addEventListener("pause", () => wave.classList.remove("is-playing"));
    player.addEventListener("ended", () => wave.classList.remove("is-playing"));
    player.addEventListener("seeked", sync);
    wave.addEventListener("click", (e) => {
      if (!player.duration) return;
      const box = wave.getBoundingClientRect();
      player.currentTime = ((e.clientX - box.left) / box.width) * player.duration;
      sync();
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
