// Security log: new security events appear at the top as they happen (the page works without this).
(() => {
  const rows = document.getElementById("security-rows");
  if (!rows || !("WebSocket" in window)) return;
  const conn = document.getElementById("security-conn");
  const labels = {};
  document.querySelectorAll("#kind option[value]").forEach((o) => { if (o.value) labels[o.value] = o.textContent; });
  const good = ["pin_fallback", "unlocked"];
  const neutral = ["house_control", "settings_changed"];
  let retry = 1000;

  const setConn = (state, text) => {
    if (!conn) return;
    conn.dataset.state = state;
    conn.querySelector(".conn__text").textContent = text;
  };

  const cell = (label, text, cls) => {
    const td = document.createElement("td");
    td.dataset.label = label;
    if (cls) td.className = cls;
    td.textContent = text || "—";
    return td;
  };

  const add = (e) => {
    if (!rows.dataset.live) return; // an older page: new events belong on the first one
    if (rows.dataset.kind && rows.dataset.kind !== e.kind) return;
    if (rows.dataset.person && rows.dataset.person !== e.person) return;
    const tr = document.createElement("tr");
    const when = new Date(e.time);
    tr.appendChild(cell("When", isNaN(when) ? "" : when.toLocaleString([], { dateStyle: "medium", timeStyle: "short" })));
    const what = cell("What", "");
    const badge = document.createElement("span");
    badge.className = "badge badge--" + (good.includes(e.kind) ? "good" : neutral.includes(e.kind) ? "neutral" : "bad");
    badge.textContent = labels[e.kind] || String(e.kind || "").replace(/_/g, " ");
    what.appendChild(badge);
    tr.appendChild(what);
    tr.appendChild(cell("Who", e.person));
    const digits = String(e.caller || "").replace(/\D/g, "");
    tr.appendChild(cell("Caller", digits ? "***" + digits.slice(-3) : "", "mono"));
    tr.appendChild(cell("Detail", e.action));
    const call = cell("Call", e.call_id ? "" : "—");
    if (e.call_id && /^[0-9A-Za-z][0-9A-Za-z._-]{0,63}$/.test(e.call_id)) {
      const a = document.createElement("a");
      a.href = "/calls/" + encodeURIComponent(e.call_id);
      a.textContent = "Open";
      call.appendChild(a);
    }
    tr.appendChild(call);
    rows.prepend(tr);
    const empty = document.getElementById("security-empty");
    if (empty) empty.remove();
    if (window.nadToast) window.nadToast(`${badge.textContent}${e.person ? ": " + e.person : ""}`);
  };

  const connect = () => {
    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const ws = new WebSocket(`${proto}//${window.location.host}/ws/events`);
    ws.addEventListener("message", (msg) => {
      let event;
      try { event = JSON.parse(msg.data); } catch (_) { return; }
      if (event.type === "connected") { setConn("open", "Live"); retry = 1000; }
      else if (event.type === "security" && event.data) add(event.data);
      else if (event.type === "error") setConn("error", "Disconnected");
    });
    ws.addEventListener("close", (ev) => {
      if (ev.code === 4401) { setConn("error", "Signed out"); return; }
      setConn("error", "Reconnecting…");
      setTimeout(connect, retry);
      retry = Math.min(retry * 2, 30000);
    });
  };
  connect();
})();
