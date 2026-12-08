// Live call view: streams engine events through the dashboard's /ws/events proxy and keeps the
// tiles and the recent calls fresh. Event text always goes in with textContent, never as HTML;
// the recent calls list is HTML the server rendered (and escaped) for /api/live.
(function () {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const conn = $("live-conn");
  const card = $("live-call");
  const list = $("live-transcript");
  const empty = $("live-empty");
  const caller = $("live-caller");
  const sub = $("live-sub");
  const badge = $("live-badge");
  const timer = $("live-timer");
  const foot = $("live-foot");
  const detail = $("live-detail");
  const recent = $("recent-list");
  const tiles = {
    answering: $("tile-answering"),
    active: $("tile-active"),
    last: $("tile-last"),
    engine: $("tile-engine"),
  };
  const isLivePage = Boolean(card);

  let currentId = card ? card.dataset.callId : "";
  let startedAt = card && card.dataset.started ? new Date(card.dataset.started) : null;
  let tick = null;
  let retry = 1000;
  let socketOpen = false;
  let refreshing = null;
  let refreshAgain = false;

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
    if (d.length === 10 && d.startsWith("0")) return `${d.slice(0, 2)} ${d.slice(2, 6)} ${d.slice(6)}`;
    return n || "Number withheld";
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

  function nearBottom() {
    return !list || list.scrollHeight - list.scrollTop - list.clientHeight < 80;
  }

  function turnNode(turn) {
    const role = ["caller", "attendant", "tool", "system"].includes(turn.role) ? turn.role : "system";
    const li = document.createElement("li");
    li.className = `turn turn--${role}`;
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
        args.textContent = Object.entries(turn.args).map(([k, v]) => `${k}: ${typeof v === "object" ? JSON.stringify(v) : v}`).join(", ");
        chip.appendChild(args);
      }
      if (turn.result !== undefined && turn.result !== null) chip.title = `Result: ${JSON.stringify(turn.result)}`;
      li.appendChild(chip);
      if (turn.text) {
        const said = document.createElement("p");
        said.className = "turn__said";
        said.textContent = `“${turn.text}”`;
        li.appendChild(said);
      }
      return li;
    }
    if (role === "system") {
      li.textContent = turn.text || "";
      return li;
    }
    const node = $("tpl-turn").content.firstElementChild.cloneNode(true);
    node.className = li.className;
    node.querySelector(".turn__who").textContent = role === "attendant" ? "Attendant" : "Caller";
    node.querySelector(".bubble p").textContent = turn.text || "";
    const meta = node.querySelector(".turn__meta");
    const parts = [[fmtOffset(turn.t_ms), ""]];
    if (turn.stt_ms) parts.push([`Heard in ${fmtMs(turn.stt_ms)}`, "timing"]);
    if (turn.llm_ms) parts.push([`Whole reply ${fmtMs(turn.llm_ms)}`, "timing"]);
    if (turn.first_words_ms) parts.push([`Answered in ${fmtMs(turn.first_words_ms)}`, "timing timing--key"]);
    parts.forEach(([text, cls]) => {
      const span = document.createElement("span");
      if (cls) span.className = cls;
      span.textContent = text;
      meta.appendChild(span);
    });
    return node;
  }

  function addTurn(turn, animate) {
    if (!list) return;
    const stick = nearBottom();
    const node = turnNode(turn);
    if (animate) node.classList.add("turn--new");
    list.appendChild(node);
    if (stick) list.scrollTop = list.scrollHeight;
  }

  function showCall(call, turns) {
    currentId = String(call.id);
    startedAt = call.started_at ? new Date(call.started_at) : new Date();
    if (caller) caller.textContent = call.contact || call.caller_name || fmtPhone(call.caller);
    if (sub) {
      const bits = [];
      if ((call.contact || call.caller_name) && call.caller) bits.push(fmtPhone(call.caller));
      bits.push(call.mode === "internal" ? "Internal" : "Outside line");
      bits.push(`started ${startedAt.toLocaleTimeString("en-AU", { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false })}`);
      sub.textContent = bits.join(" · ");
    }
    if (badge) badge.replaceChildren(badgeEl("In progress", "live"));
    if (empty) empty.hidden = true;
    if (foot && detail) {
      detail.href = `/calls/${encodeURIComponent(call.id)}`;
      foot.hidden = false;
    }
    if (turns && list) {
      list.replaceChildren();
      turns.forEach((t) => addTurn(t, false));
      list.scrollTop = list.scrollHeight;
    }
    startTimer();
  }

  function onCallStarted(call) {
    if (!isLivePage || !call || call.id == null) return;
    showCall(call, []);
    document.dispatchEvent(new Event("refresh-status"));
  }

  function onCallEnded(call) {
    if (!isLivePage) return;
    if (call && String(call.id) === currentId) {
      clearInterval(tick);
      const [label, tone] = OUTCOMES[call.outcome] || [call.outcome ? String(call.outcome) : "Ended", "neutral"];
      if (badge) badge.replaceChildren(badgeEl(label, tone));
      if (foot && detail) {
        detail.href = `/calls/${encodeURIComponent(call.id)}`;
        foot.hidden = false;
      }
    }
    refresh();
    document.dispatchEvent(new Event("refresh-status"));
  }

  // Pull the tiles, the call in progress and the recent calls from the dashboard.
  async function refresh() {
    if (!isLivePage) return;
    if (refreshing) { refreshAgain = true; return refreshing; }
    refreshing = (async () => {
      try {
        const resp = await fetch("/api/live", { credentials: "same-origin", headers: { "X-Requested-With": "fetch" } });
        if (resp.status === 401) { window.location.href = "/login?ok=expired&next=/live"; return; }
        const data = await resp.json();
        const st = data.status;
        setTile(tiles.answering, st ? (st.answering_outside ? "On" : "Off") : "—");
        setTile(tiles.active, st ? String(st.active_calls) : "—");
        setTile(tiles.last, data.last_call || "—");
        if (tiles.engine) {
          if (st) tiles.engine.textContent = st.version;
          else tiles.engine.replaceChildren(Object.assign(document.createElement("span"), { className: "text-bad", textContent: "Unreachable" }));
        }
        syncToggle(st);
        if (recent && typeof data.recent_html === "string" && data.ok) {
          // Rows that weren't there before slide in.
          const seen = new Set([...recent.querySelectorAll("a")].map((a) => a.getAttribute("href")));
          recent.innerHTML = data.recent_html;
          recent.querySelectorAll("a").forEach((a) => { if (seen.size && !seen.has(a.getAttribute("href"))) a.parentElement.classList.add("is-new"); });
        }
        if (data.active && String(data.active.id) !== currentId) {
          showCall(data.active, data.active.turns || []);
        } else if (data.active && list && (data.active.turns || []).length > list.children.length) {
          showCall(data.active, data.active.turns);  // we missed turns while disconnected
        } else if (!data.active && currentId && badge && badge.textContent.trim() === "In progress") {
          // The call ended while we weren't listening.
          clearInterval(tick);
          badge.replaceChildren(badgeEl("Ended", "neutral"));
        }
        if (window.nadSetBadge && data.new_messages != null) window.nadSetBadge(data.new_messages);
      } catch (_) {
        /* keep what is on screen; the header pill shows the engine state */
      } finally {
        refreshing = null;
        if (refreshAgain) { refreshAgain = false; refresh(); }
      }
    })();
    return refreshing;
  }

  // A tile whose value changed flashes once (the stylesheet decides how).
  function setTile(el, value) {
    if (!el || el.textContent.trim() === value) return;
    el.textContent = value;
    el.classList.remove("is-changed");
    void el.offsetWidth;  // restart the animation
    el.classList.add("is-changed");
  }

  function syncToggle(st) {
    const btn = $("answering-toggle");
    if (!btn || !st) return;
    const form = btn.form;
    form.querySelector('input[name="value"]').value = st.answering_outside ? "off" : "on";
    btn.textContent = st.answering_outside ? "Turn off" : "Turn on";
    btn.classList.toggle("button--primary", !st.answering_outside);
    form.dataset.confirm = st.answering_outside ? "Stop the attendant answering the outside line? Calls will ring the house phones." : "";
  }

  function handle(event) {
    const data = (event && event.data) || {};
    switch (event && event.type) {
      case "connected":
        setConn("open", "Live");
        socketOpen = true;
        retry = 1000;
        refresh();  // catch up on anything that happened while we were connecting
        break;
      case "call_started":
        onCallStarted(data);
        break;
      case "turn": {
        if (!isLivePage) break;
        const turn = data.turn || data;
        if (data.call_id != null && String(data.call_id) !== currentId) {
          onCallStarted({ id: data.call_id });
          refresh();  // fills in the caller's details
        }
        if (empty) empty.hidden = true;
        addTurn(turn, true);
        break;
      }
      case "call_ended":
        onCallEnded(data);
        break;
      case "message":
        if (window.nadToast) {
          const who = typeof data.for_person === "string" && data.for_person ? data.for_person : "the household";
          window.nadToast(`New message for ${who}`, "/messages");
        }
        document.dispatchEvent(new Event("refresh-status"));
        break;
      case "error":
        setConn("error", typeof data.message === "string" ? data.message : "Disconnected");
        break;
      default:
        break;
    }
  }

  let ws = null;
  function connect() {
    if (ws && ws.readyState <= 1) return;
    setConn("connecting", "Connecting…");
    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    ws = new WebSocket(`${proto}//${window.location.host}/ws/events`);
    ws.addEventListener("message", (msg) => {
      let event;
      try { event = JSON.parse(msg.data); } catch (_) { return; }  // ignore malformed events
      try { handle(event); } catch (err) { console.warn("live event", err); }
    });
    ws.addEventListener("close", (ev) => {
      socketOpen = false;
      ws = null;
      if (ev.code === 4401) {
        setConn("error", "Signed out");
        return;
      }
      setConn("error", "Reconnecting…");
      setTimeout(connect, retry);
      retry = Math.min(retry * 2, 30000);
    });
  }

  // Polling backs the socket up: quick while it is down, slow while it is up.
  setInterval(() => {
    if (document.hidden) return;
    refresh();
  }, 20000);
  setInterval(() => {
    if (!document.hidden && !socketOpen) refresh();
  }, 5000);
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) return;
    refresh();
    if (!ws) { retry = 1000; connect(); }
  });
  window.addEventListener("pageshow", (ev) => { if (ev.persisted) refresh(); });  // back/forward cache

  if (startedAt && !isNaN(startedAt) && badge && badge.textContent.trim() === "In progress") startTimer();
  if ("WebSocket" in window) connect();
  else setConn("error", "Live updates need a newer browser");
})();
