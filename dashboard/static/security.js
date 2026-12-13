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
  let detailLabels = {};
  try { detailLabels = JSON.parse(rows.dataset.detailLabels || "{}"); } catch (_) { /* plain codes then */ }
  // Same as model.security_detail: nothing when it repeats the kind, codes as words, free text as is.
  const detail = (kind, action) => {
    action = String(action || "");
    if (action === kind || action === "verify") return "";
    if (!/^[a-z_]+(, ?[a-z_]+)*$/.test(action)) return action;
    return action.split(/, ?/).map((c) => detailLabels[c] || c.replace(/_/g, " ")).join(", ");
  };

  // Same as the server's datetime filter ("Mon 7 Dec, 00:12"), in the dashboard's timezone.
  const when = (iso) => {
    const d = new Date(iso);
    if (isNaN(d)) return "";
    let opts = { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", hourCycle: "h23" };
    try { new Intl.DateTimeFormat("en-AU", { timeZone: rows.dataset.tz }); opts.timeZone = rows.dataset.tz; } catch (_) { /* browser time */ }
    const p = {};
    new Intl.DateTimeFormat("en-AU", opts).formatToParts(d).forEach((x) => { p[x.type] = x.value; });
    return `${p.weekday} ${p.day} ${p.month}, ${p.hour}:${p.minute}`;
  };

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
    tr.appendChild(cell("When", when(e.time), "nowrap"));
    const what = cell("What", "");
    what.textContent = ""; // the badge fills it
    const badge = document.createElement("span");
    badge.className = "badge badge--" + (good.includes(e.kind) ? "good" : neutral.includes(e.kind) ? "neutral" : "bad");
    badge.textContent = labels[e.kind] || String(e.kind || "").replace(/_/g, " ");
    what.appendChild(badge);
    tr.appendChild(what);
    tr.appendChild(cell("Who", e.person));
    const digits = String(e.caller || "").replace(/\D/g, "");
    tr.appendChild(cell("Caller", digits ? "***" + digits.slice(-3) : "", "mono"));
    tr.appendChild(cell("Detail", detail(e.kind, e.action)));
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
