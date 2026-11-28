// Live call view: streams engine events through the dashboard's /ws/events proxy.
// All event text is inserted with textContent, never as HTML.
(function () {
  "use strict";

  const conn = document.getElementById("live-conn");
  const card = document.getElementById("live-call");
  const list = document.getElementById("live-transcript");
  const empty = document.getElementById("live-empty");
  const caller = document.getElementById("live-caller");
  const sub = document.getElementById("live-sub");
  const badge = document.getElementById("live-badge");
  const timer = document.getElementById("live-timer");
  const foot = document.getElementById("live-foot");
  const detail = document.getElementById("live-detail");
  const activeTile = document.getElementById("tile-active");

  let currentId = card ? card.dataset.callId : "";
  let startedAt = card && card.dataset.started ? new Date(card.dataset.started) : null;
  let tick = null;
  let retry = 1000;

  function setConn(state, label) {
    if (!conn) return;
    conn.dataset.state = state;
    conn.querySelector(".conn__text").textContent = label;
  }

  function fmtMs(ms) {
    if (ms == null) return "";
    return ms >= 1000 ? `${(ms / 1000).toFixed(1)} s` : `${Math.round(ms)} ms`;
  }
  function fmtOffset(ms) {
    const s = Math.floor((ms || 0) / 1000);
    return `+${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
  }
  function fmtPhone(n) {
    const d = String(n || "").replace(/\D/g, "");
    if (d.length === 10 && d.startsWith("04")) return `${d.slice(0, 4)} ${d.slice(4, 7)} ${d.slice(7)}`;
    return n || "Unknown";
  }
  function badgeEl(text, tone) {
    const el = document.createElement("span");
    el.className = `badge badge--${tone}`;
    el.textContent = text;
    return el;
  }

  const OUTCOMES = {
    transfer: ["Transferred", "good"],
    message: ["Message taken", "info"],
    hangup: ["Ended by attendant", "neutral"],
    caller_hung_up: ["Caller hung up", "neutral"],
    fallback: ["Fallback", "warn"],
  };

  function startTimer() {
    clearInterval(tick);
    if (!timer || !startedAt || isNaN(startedAt)) return;
    const update = () => {
      const s = Math.max(0, Math.floor((Date.now() - startedAt.getTime()) / 1000));
      timer.textContent = `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
    };
    update();
    tick = setInterval(update, 1000);
  }

  function addTurn(turn) {
    if (!list) return;
    const role = turn.role || "system";
    const li = document.createElement("li");
    li.className = `turn turn--${role} turn--new`;
    if (role === "tool") {
      const chip = document.createElement("span");
      chip.className = "chip";
      const name = document.createElement("span");
      name.className = "chip__name";
      name.textContent = turn.tool || "tool";
      chip.appendChild(name);
      if (turn.args && typeof turn.args === "object") {
        const args = document.createElement("span");
        args.className = "chip__args";
        args.textContent = Object.entries(turn.args).map(([k, v]) => `${k}: ${v}`).join(", ");
        chip.appendChild(args);
      }
      chip.title = `Result: ${JSON.stringify(turn.result)}`;
      li.appendChild(chip);
    } else if (role === "system") {
      li.textContent = turn.text || "";
    } else {
      const tpl = document.getElementById("tpl-turn");
      const node = tpl.content.firstElementChild.cloneNode(true);
      node.className = li.className;
      node.querySelector(".turn__who").textContent = role === "attendant" ? "Attendant" : "Caller";
      node.querySelector(".bubble p").textContent = turn.text || "";
      const meta = node.querySelector(".turn__meta");
      const parts = [[fmtOffset(turn.t_ms), ""]];
      if (turn.stt_ms) parts.push([`STT ${fmtMs(turn.stt_ms)}`, "timing"]);
      if (turn.llm_ms) parts.push([`LLM ${fmtMs(turn.llm_ms)}`, "timing"]);
      if (turn.first_words_ms) parts.push([`First words ${fmtMs(turn.first_words_ms)}`, "timing timing--key"]);
      parts.forEach(([text, cls]) => {
        const span = document.createElement("span");
        if (cls) span.className = cls;
        span.textContent = text;
        meta.appendChild(span);
      });
      list.appendChild(node);
      list.scrollTop = list.scrollHeight;
      return;
    }
    list.appendChild(li);
    list.scrollTop = list.scrollHeight;
  }

  function onCallStarted(call) {
    currentId = String(call.id);
    startedAt = call.started_at ? new Date(call.started_at) : new Date();
    if (list) list.replaceChildren();
    if (empty) empty.hidden = true;
    if (foot) foot.hidden = true;
    if (caller) caller.textContent = call.caller_name || fmtPhone(call.caller);
    if (sub) sub.textContent = `${fmtPhone(call.caller)} · ${call.mode === "internal" ? "Internal" : "Outside line"} · just now`;
    if (badge) badge.replaceChildren(badgeEl("In progress", "live"));
    if (activeTile) activeTile.textContent = String((parseInt(activeTile.textContent, 10) || 0) + 1);
    startTimer();
    document.dispatchEvent(new Event("refresh-status"));
  }

  function onCallEnded(call) {
    if (String(call.id) !== currentId) return;
    clearInterval(tick);
    const [label, tone] = OUTCOMES[call.outcome] || [call.outcome || "Ended", "neutral"];
    if (badge) badge.replaceChildren(badgeEl(label, tone));
    if (foot && detail) {
      detail.href = `/calls/${encodeURIComponent(call.id)}`;
      foot.hidden = false;
    }
    if (activeTile) activeTile.textContent = String(Math.max(0, (parseInt(activeTile.textContent, 10) || 1) - 1));
    document.dispatchEvent(new Event("refresh-status"));
  }

  function handle(event) {
    const data = event.data || {};
    switch (event.type) {
      case "connected":
        setConn("open", "Live");
        retry = 1000;
        break;
      case "call_started":
        onCallStarted(data);
        break;
      case "turn": {
        const turn = data.turn || data;
        if (data.call_id != null && String(data.call_id) !== currentId) {
          onCallStarted({ id: data.call_id });
        }
        if (empty) empty.hidden = true;
        addTurn(turn);
        break;
      }
      case "call_ended":
        onCallEnded(data);
        break;
      case "message":
        if (window.nadToast) window.nadToast(`New message for ${data.for_person || "the household"}`, "/messages");
        break;
      case "error":
        setConn("error", data.message || "Disconnected");
        break;
      default:
        break;
    }
  }

  function connect() {
    setConn("connecting", "Connecting…");
    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const ws = new WebSocket(`${proto}//${window.location.host}/ws/events`);
    ws.addEventListener("message", (msg) => {
      try { handle(JSON.parse(msg.data)); } catch (_) { /* ignore malformed events */ }
    });
    ws.addEventListener("close", () => {
      setConn("error", "Reconnecting…");
      setTimeout(connect, retry);
      retry = Math.min(retry * 2, 30000);
    });
  }

  if (startedAt) startTimer();
  if ("WebSocket" in window) connect();
  else setConn("error", "Live updates need a newer browser");
})();
